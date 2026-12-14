
$ProjectRoot = $PSScriptRoot

$BackendPath = Join-Path $ProjectRoot "backend"
$FrontendPath = Join-Path $ProjectRoot "frontend"
$VenvActivate = Join-Path $ProjectRoot ".venv312\Scripts\Activate.ps1"

if (!(Test-Path $VenvActivate)) {
    Write-Error "Python environment .venv312 not found."
    exit 1
}

if (!(Test-Path (Join-Path $FrontendPath "package.json"))) {
    Write-Error "Frontend package.json not found."
    exit 1
}

Write-Host "Starting RAG Learning Platform..." -ForegroundColor Green

$BackendCommand = "Set-Location '$BackendPath'; & '$VenvActivate'; python -m uvicorn app.main:app --reload"

$FrontendCommand = "Set-Location '$FrontendPath'; npm run dev"

Start-Process powershell.exe -ArgumentList "-NoExit", "-Command", $BackendCommand

Start-Sleep -Seconds 2

Start-Process powershell.exe -ArgumentList "-NoExit", "-Command", $FrontendCommand

Write-Host "Backend and frontend startup windows opened." -ForegroundColor Green
