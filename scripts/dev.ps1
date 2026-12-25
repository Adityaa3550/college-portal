# Starts the project's own local database (port 5433) and the site at http://127.0.0.1:8000
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$pg = 'C:\Program Files\PostgreSQL\18\bin'
& "$pg\pg_isready.exe" -q -h 127.0.0.1 -p 5433
if ($LASTEXITCODE -ne 0) {
    Start-Process -WindowStyle Hidden "$pg\pg_ctl.exe" -ArgumentList "-D `"$PWD\var\pgdata`" -l `"$PWD\var\postgres.log`" -w start"
    # Not Start-Process -Wait: that also waits for the database itself, which keeps running.
    foreach ($try in 1..30) {
        Start-Sleep 1
        & "$pg\pg_isready.exe" -q -h 127.0.0.1 -p 5433
        if ($LASTEXITCODE -eq 0) { break }
    }
    if ($LASTEXITCODE -ne 0) { throw 'The database did not start. See var\postgres.log.' }
}
& .venv\Scripts\python.exe -m alembic upgrade head
# Request logging is off because password links appear in addresses.
& .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app --no-access-log
