<#
.SYNOPSIS
  Installs the WLED Streamer web server on a Windows server (or any Windows PC)
  so it runs in the background from boot, with nobody logged in.

.DESCRIPTION
  - Copies the program to "C:\Program Files\WLEDStreamer"
  - Keeps settings, uploaded media, your animations and server.log in
    "C:\ProgramData\WLEDStreamer"
  - Creates a scheduled task "WLED Streamer Server" that starts at boot as
    SYSTEM, and re-launches it within 5 minutes if it ever stops
  - Opens the web port in Windows Firewall (Domain and Private networks)
  - Lets only Administrators and SYSTEM read the data folder (it holds your
    private calendar links)
  - With -Folders, approves extra folders for "Folder" playlists (the phone
    page can only use the uploads folder and folders approved here; the list
    is allowed_folders.txt in the data folder, one folder per line)

  Uses WLEDStreamerServer.exe if it's next to this script (no Python needed),
  otherwise runs wled_server.py with an installed Python 3 (all-users install).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install_server.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install_server.ps1 -Port 8080 -Password "my secret"
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install_server.ps1 -Port 8080 -Folders "D:\LED\GIFs;E:\More GIFs"
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install_server.ps1 -Uninstall
#>
#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [int]$Port = 8080,
    [string]$Password = "",
    [string]$InstallDir = (Join-Path $env:ProgramFiles "WLEDStreamer"),
    [string]$DataDir = (Join-Path $env:ProgramData "WLEDStreamer"),
    [string]$Folders = "",     # extra folders the server may read GIFs from, separated by ;
    [switch]$AllNetworks,      # also open the port on "Public" networks
    [switch]$AllowUserPython,  # allow running a per-user Python install under SYSTEM (not recommended)
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "WLED Streamer Server"
$RuleName = "WLED Streamer Server"
$Here = $PSScriptRoot

function Say($msg, $color = "Gray") { Write-Host $msg -ForegroundColor $color }

function Remove-Existing {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($t) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Say "Removed scheduled task '$TaskName'."
    }
    # make sure no copy is still running from the install folder
    Get-Process -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -and $_.Path.StartsWith($InstallDir, [System.StringComparison]::OrdinalIgnoreCase)
    } | Stop-Process -Force -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -and $_.CommandLine -like "*$InstallDir*wled_server.py*"
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    if (Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue) {
        Remove-NetFirewallRule -DisplayName $RuleName
        Say "Removed firewall rule '$RuleName'."
    }
}

# ---------------------------------------------------------------- uninstall
if ($Uninstall) {
    Remove-Existing
    if (Test-Path $InstallDir) {
        Remove-Item -Recurse -Force $InstallDir
        Say "Removed $InstallDir."
    }
    Say "Uninstalled. Your settings and media are still in $DataDir (delete that folder to remove them)." Green
    exit 0
}

# ---------------------------------------------------------------- what to run
$exeSrc = Join-Path $Here "WLEDStreamerServer.exe"
$useExe = Test-Path $exeSrc
if (-not $useExe -and -not (Test-Path (Join-Path $Here "wled_server.py"))) {
    throw "Run this script from the WLEDStreamer folder (next to WLEDStreamerServer.exe or wled_server.py)."
}

$python = $null
if (-not $useExe) {
    Say "WLEDStreamerServer.exe not found - using Python instead."
    $candidates = @()
    foreach ($cmd in @("py", "python")) {
        $c = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($c) {
            try {
                if ($cmd -eq "py") { $p = & py -3 -c "import sys; print(sys.executable)" 2>$null }
                else { $p = & python -c "import sys; print(sys.executable)" 2>$null }
                if ($p -and (Test-Path $p.Trim())) { $candidates += $p.Trim() }
            } catch { }
        }
    }
    $python = $candidates | Where-Object { $_ -notlike "*WindowsApps*" } | Select-Object -First 1
    if (-not $python) {
        throw "Python 3 wasn't found. Install it from python.org ('Install for all users' and 'Add to PATH'), or build WLEDStreamerServer.exe with build_server_exe.bat and put it next to this script."
    }
    if ($python -like "$env:SystemDrive\Users\*" -and -not $AllowUserPython) {
        throw "Refusing to run a per-user Python ($python) as SYSTEM. Install Python for all users, use WLEDStreamerServer.exe, or pass -AllowUserPython if you accept the risk."
    }
    # the task runs as SYSTEM, which doesn't see per-user packages, so check without them
    $env:PYTHONNOUSERSITE = "1"
    & $python -c "import PIL, numpy, cv2" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Say "Installing Pillow and OpenCV for $python ..."
        & $python -m pip install --upgrade pillow opencv-python
        & $python -c "import PIL, numpy, cv2"
        if ($LASTEXITCODE -ne 0) { throw "Pillow/OpenCV still can't be imported by $python." }
    }
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"
    if (Test-Path $pythonw) { $python = $pythonw }
}

# ---------------------------------------------------------------- install
Remove-Existing

Say "Copying program to $InstallDir ..."
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
if ($useExe) {
    Copy-Item $exeSrc $InstallDir -Force
} else {
    foreach ($item in @("wled_server.py", "wled_core.py", "web", "animations")) {
        $src = Join-Path $Here $item
        if (-not (Test-Path $src)) { throw "Missing $item next to this script." }
        Copy-Item $src $InstallDir -Recurse -Force
    }
}
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $DataDir "media") | Out-Null

# Settings and password live in DataDir: only Administrators and SYSTEM may read it.
try {
    & icacls.exe $DataDir /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls returned $LASTEXITCODE" }
} catch {
    Say "Couldn't restrict access to $DataDir ($_). The server still works; other users of this PC could read its settings." Yellow
}

# Keep the password inside the ACL-restricted DataDir instead of in the Task Scheduler command line.
$passwordFile = Join-Path $DataDir "password.txt"
if ($Password) {
    # Create an empty file first, replace its DACL with ONLY SYSTEM and Administrators, and verify before writing.
    Set-Content -LiteralPath $passwordFile -Value "" -NoNewline -Encoding UTF8
    $acl = New-Object System.Security.AccessControl.FileSecurity
    $acl.SetAccessRuleProtection($true, $false)
    $sysSid = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-18")
    $admSid = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-544")
    $full = [System.Security.AccessControl.FileSystemRights]::FullControl
    $allow = [System.Security.AccessControl.AccessControlType]::Allow
    $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($sysSid, $full, $allow)))
    $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($admSid, $full, $allow)))
    Set-Acl -LiteralPath $passwordFile -AclObject $acl
    $check = Get-Acl -LiteralPath $passwordFile
    $allowedSids = @("S-1-5-18", "S-1-5-32-544")
    $unexpected = $check.Access | Where-Object {
        $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value -notin $allowedSids
    }
    if ($check.AreAccessRulesProtected -ne $true -or $unexpected) {
        Remove-Item -LiteralPath $passwordFile -Force -ErrorAction SilentlyContinue
        throw "Could not lock down ACL on $passwordFile; aborting instead of writing plaintext password."
    }
    Set-Content -LiteralPath $passwordFile -Value $Password -NoNewline -Encoding UTF8
} elseif (Test-Path -LiteralPath $passwordFile) {
    Remove-Item -LiteralPath $passwordFile -Force
}

# Folders (besides uploads) that "Folder" playlists may read. Without -Folders an existing list is kept.
$allowedFile = Join-Path $DataDir "allowed_folders.txt"
if ($Folders) {
    $list = @($Folders -split ";" | ForEach-Object { $_.Trim().Trim([char]34) } | Where-Object { $_ })
    foreach ($f in $list) {
        if (-not (Test-Path -LiteralPath $f -PathType Container)) { Say "Note: folder not found (approved anyway): $f" Yellow }
    }
    Set-Content -LiteralPath $allowedFile -Value $list -Encoding UTF8
    Say "Approved folders for playlists: $($list -join ', ')"
} elseif (-not (Test-Path -LiteralPath $allowedFile)) {
    Set-Content -LiteralPath $allowedFile -Encoding UTF8 -Value @(
        "# Folders the WLED Streamer server may read GIFs and videos from, one per line.",
        "# The uploads folder is always allowed. Example:",
        "# D:\LED\GIFs")
}

$argList = @("--port", "$Port", "--data", "`"$DataDir`"", "--log")
if ($Password) { $argList += @("--password-file", "`"$passwordFile`"") }
if ($useExe) {
    $exe = Join-Path $InstallDir "WLEDStreamerServer.exe"
    $arguments = $argList -join " "
} else {
    $exe = $python
    $arguments = ("`"" + (Join-Path $InstallDir "wled_server.py") + "`" ") + ($argList -join " ")
}

Say "Creating scheduled task '$TaskName' ..."
$action = New-ScheduledTaskAction -Execute $exe -Argument $arguments -WorkingDirectory $InstallDir
$atBoot = New-ScheduledTaskTrigger -AtStartup
# a "watchdog" trigger: every 5 minutes; does nothing while it's already running
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($atBoot, $watchdog) `
    -Principal $principal -Settings $settings `
    -Description "WLED Streamer web server (http://<this server>:$Port). Installed by install_server.ps1." | Out-Null

Say "Opening TCP port $Port in Windows Firewall ..."
$profiles = if ($AllNetworks) { "Domain,Private,Public" } else { "Domain,Private" }
New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Protocol TCP -LocalPort $Port `
    -Action Allow -Profile $profiles -Description "WLED Streamer web page" | Out-Null

Say "Starting ..."
Start-ScheduledTask -TaskName $TaskName

# ---------------------------------------------------------------- check it answers
$headers = @{}
if ($Password) {
    $headers["Authorization"] = "Basic " + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("admin:$Password"))
}
$ok = $false
for ($i = 0; $i -lt 40 -and -not $ok; $i++) {
    Start-Sleep -Milliseconds 750
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Port/api/state" -Headers $headers -TimeoutSec 3
        if ($r.StatusCode -eq 200) { $ok = $true }
    } catch { }
}

Write-Host ""
if ($ok) {
    Say "WLED Streamer server is running." Green
} else {
    Say "The task was created but the server didn't answer yet. Check $DataDir\server.log" Yellow
    Say "and Task Scheduler > '$TaskName' > History. It may just need a few more seconds." Yellow
}
$ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {
    $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*"
} | Select-Object -ExpandProperty IPAddress
foreach ($ip in $ips) { Say "  Open  http://${ip}:$Port  on your phone" Cyan }
Say ""
Say "Settings, media and log:  $DataDir"
Say "Program:                  $InstallDir"
Say "To remove:                powershell -ExecutionPolicy Bypass -File .\install_server.ps1 -Uninstall"
