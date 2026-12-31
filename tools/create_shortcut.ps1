# Creates a "Night Uploader" shortcut with the app's icon in the project folder.
#   -Desktop     also put one on the desktop
#   -StartMenu   also add it to the Start menu
param([switch]$Desktop, [switch]$StartMenu)

$root = Split-Path $PSScriptRoot -Parent
$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonw) { Write-Error "pythonw.exe not found. Install Python and add it to PATH first."; exit 1 }

$targets = @(Join-Path $root "Night Uploader.lnk")
if ($Desktop)   { $targets += Join-Path ([Environment]::GetFolderPath("Desktop")) "Night Uploader.lnk" }
if ($StartMenu) { $targets += Join-Path ([Environment]::GetFolderPath("Programs")) "Night Uploader.lnk" }

$shell = New-Object -ComObject WScript.Shell
foreach ($path in $targets) {
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = '"' + (Join-Path $root "Night Uploader.pyw") + '"'
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = (Join-Path $root "app\icon.ico") + ",0"
    $lnk.Description = "Uploads your gameplay to YouTube"
    $lnk.Save()
    Write-Output "Created $path"
}
