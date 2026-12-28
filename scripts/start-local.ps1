# Start ECIP locally (Java Control Plane + Python Intelligence API + React Frontend)
$Root = Split-Path -Parent $PSScriptRoot
$JavaHome = "C:\Program Files\Java\jdk-21.0.12.1"
$MvnCmd = "$Root\.tools\apache-maven-3.9.9\bin\mvn.cmd"

Write-Host "Starting ECIP Java Control Plane (Spring Boot) on http://localhost:8080 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$env:JAVA_HOME='$JavaHome'; `$env:PATH='$JavaHome\bin;' + `$env:PATH; Set-Location '$Root\backend\control-plane'; & '$MvnCmd' spring-boot:run"

Write-Host "Starting ECIP Python Intelligence API & MCP (FastAPI) on http://localhost:8000 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$env:ECIP_CONTROL_PLANE_URL='http://localhost:8080'; Set-Location '$Root\backend\intelligence-api'; .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000"

Write-Host "Starting ECIP Frontend (React + Vite) on http://localhost:5173 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$Root\frontend'; npm.cmd run dev"

Write-Host ""
Write-Host "Java Control Plane:    http://localhost:8080/health" -ForegroundColor Green
Write-Host "Python Intelligence:   http://localhost:8000/docs" -ForegroundColor Green
Write-Host "Frontend UI:           http://localhost:5173" -ForegroundColor Green
Write-Host "Demo login: admin@ecip.local / ecip1234" -ForegroundColor Yellow
