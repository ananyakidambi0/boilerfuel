$ErrorActionPreference = "Stop"
$python = "C:\Users\aquak\AppData\Local\Python\bin\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}
& $python "$PSScriptRoot\server.py"
