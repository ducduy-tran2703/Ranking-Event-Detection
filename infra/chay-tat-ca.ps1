#Requires -Version 5.1
<#
.SYNOPSIS
  Bat / tat / xem trang thai toan bo he thong EventRank tren Windows (tuong duong `make up|down|status` tren WSL/Linux).

.EXAMPLE
  .\infra\chay-tat-ca.cmd up
  .\infra\chay-tat-ca.cmd up -NoQdrant -NoWorker
  .\infra\chay-tat-ca.cmd up -Detach
  .\infra\chay-tat-ca.cmd status
  .\infra\chay-tat-ca.cmd down
  .\infra\chay-tat-ca.cmd down -StopQdrant
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("up", "down", "status", "help")]
    [string]$Action = "up",

    [switch]$NoCrawler,
    [switch]$NoWorker,
    [switch]$ForceWorker,
    [switch]$NoQdrant,
    [switch]$StopQdrant,
    [switch]$Detach,
    [int]$WorkerMinFreeMB = 2000,
    [int]$ApiPort = 8000,
    [string]$WebHost = "127.0.0.1",
    [string]$WebDir = "apps\web"
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

# Ho tro ca bien moi truong giong `make up` tren WSL (CRAWLER=0, WORKER=0|1|auto, QDRANT=0, DETACH=1, QDRANT_STOP=1)
$UseCrawler = (-not $NoCrawler) -and ($env:CRAWLER -ne "0")
$UseQdrant = (-not $NoQdrant) -and ($env:QDRANT -ne "0")
$DoStopQdrant = $StopQdrant -or ($env:QDRANT_STOP -eq "1")
$DoDetach = $Detach -or ($env:DETACH -eq "1")
if ($env:API_PORT -match '^\d+$') { $ApiPort = [int]$env:API_PORT }
if ($env:WORKER_MIN_FREE_MB -match '^\d+$') { $WorkerMinFreeMB = [int]$env:WORKER_MIN_FREE_MB }
if ($env:WEB_HOST) { $WebHost = $env:WEB_HOST }
if ($env:WEB_DIR) { $WebDir = $env:WEB_DIR }

$WorkerMode = if ($NoWorker) { "0" } elseif ($ForceWorker) { "1" } elseif ($env:WORKER) { $env:WORKER } else { "auto" }

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).ProviderPath
Set-Location $Root

$LogDir = Join-Path $Root "data\logs"
$RunDir = Join-Path $Root "data\run"
$EnvFile = Join-Path $Root ".env"
$Services = @("crawler", "api", "web", "worker")
$Started = New-Object System.Collections.Generic.List[string]

$DockerDesktopExe = if ($env:DOCKER_DESKTOP_EXE) {
    $env:DOCKER_DESKTOP_EXE
} else {
    "C:\Program Files\Docker\Docker\Docker Desktop.exe"
}

# Bat UTF-8 cho Python tren Windows (tranh UnicodeEncodeError cp1252 voi log tieng Viet)
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

function Write-Step([string]$Msg) { Write-Host "" ; Write-Host ">> $Msg" -ForegroundColor Cyan }
function Write-Ok([string]$Msg)   { Write-Host "  [OK] $Msg" -ForegroundColor Green }
function Write-Warn([string]$Msg) { Write-Host "  [!]  $Msg" -ForegroundColor Yellow }
function Write-Fail([string]$Msg) { Write-Host "  [X]  $Msg" -ForegroundColor Red }
function Die([string]$Msg)        { Write-Fail $Msg; exit 1 }

function Invoke-Native([scriptblock]$Block) {
    # PS 5.1 voi ErrorActionPreference=Stop nem NativeCommandError khi lenh ngoai ghi stderr va dung 2>&1/*>
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Block
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Show-Help {
    Write-Host @"
EventRank Windows Launcher (tuong duong make up / status / down tren WSL)

Cach dung:
  .\infra\chay-tat-ca.cmd up                     Bat tat ca (Ctrl+C de tat)
  .\infra\chay-tat-ca.cmd up -NoQdrant           Bo qua Qdrant (khi chua bat Docker Desktop)
  .\infra\chay-tat-ca.cmd up -NoWorker           Khong chay worker (may it RAM <= 8 GB)
  .\infra\chay-tat-ca.cmd up -NoCrawler          Khong bat crawler
  .\infra\chay-tat-ca.cmd up -ForceWorker        Ep bat worker du RAM trong < 2000 MB
  .\infra\chay-tat-ca.cmd up -Detach             Bat xong tra terminal; tat bang down
  .\infra\chay-tat-ca.cmd status                 Xem trang thai cac dich vu va RAM trong
  .\infra\chay-tat-ca.cmd down                   Tat cac dich vu da bat
  .\infra\chay-tat-ca.cmd down -StopQdrant       Tat ca container Qdrant

Log: data\logs\<dich-vu>.log  |  PID: data\run\<dich-vu>.pid
"@
}

function Get-FreeRamMB {
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        return [int][math]::Floor($os.FreePhysicalMemory / 1024)
    } catch {
        return 0
    }
}

function Get-EnvValue([string]$Key) {
    if (-not (Test-Path $EnvFile)) { return "" }
    foreach ($line in (Get-Content -Path $EnvFile -Encoding UTF8)) {
        $s = $line.Trim()
        if (-not $s -or $s.StartsWith("#")) { continue }
        if ($s -match ("^" + [regex]::Escape($Key) + "=(.*)$")) {
            return $Matches[1].Trim().Trim('"').Trim("'")
        }
    }
    return ""
}

function Get-ServicePort([string]$Name) {
    switch ($Name) {
        "crawler" { return 8002 }
        "api"     { return $ApiPort }
        "web"     { return 5173 }
        default   { return 0 }
    }
}

function Get-ServiceUrl([string]$Name) {
    switch ($Name) {
        "crawler" { return "http://localhost:8002/crawl/jobs" }
        "api"     { return "http://localhost:$ApiPort/docs" }
        "web"     { return "http://localhost:5173" }
        default   { return "-" }
    }
}

function Test-PortListening([int]$Port) {
    if ($Port -le 0) { return $false }
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $ar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $ar.AsyncWaitHandle.WaitOne(250, $false)
        if ($ok -and $client.Connected) {
            $client.EndConnect($ar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 3) {
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
    } catch {
        return $false
    }
}

function Get-ServicePid([string]$Name) {
    $pidFile = Join-Path $RunDir "$Name.pid"
    if (-not (Test-Path $pidFile)) { return 0 }
    $raw = (Get-Content -Path $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($raw -notmatch '^\d+$') {
        Remove-Item -Force $pidFile -ErrorAction SilentlyContinue
        return 0
    }
    $procId = [int]$raw
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc) { return $procId }
    Remove-Item -Force $pidFile -ErrorAction SilentlyContinue
    return 0
}

function Start-BgService([string]$Name, [string]$Command) {
    $existing = Get-ServicePid $Name
    if ($existing -gt 0) {
        Write-Ok "$Name da chay san (PID $existing)"
        return $true
    }
    $port = Get-ServicePort $Name
    if ($port -gt 0 -and (Test-PortListening $port)) {
        Write-Warn "${Name}: cong $port dang bi tien trinh khac dung, bo qua (tat tien trinh do hoac dung luon)"
        return $false
    }
    $logPath = Join-Path $LogDir "$Name.log"
    "" | Set-Content -Path $logPath -Encoding UTF8
    # Dung cmd.exe /c de gop ca stdout va stderr vao chung 1 file log (Start-Process PS 5.1 khong cho tro chung 1 file)
    $fullCmd = "$Command >> `"$logPath`" 2>&1"
    $proc = Start-Process -FilePath "cmd.exe" -ArgumentList @("/d", "/s", "/c", "`"$fullCmd`"") `
        -WorkingDirectory $Root -WindowStyle Hidden -PassThru
    Set-Content -Path (Join-Path $RunDir "$Name.pid") -Value $proc.Id -Encoding ASCII
    [void]$Started.Add($Name)
    Write-Ok "$Name dang khoi dong (PID $($proc.Id), log data\logs\$Name.log)"
    return $true
}

function Wait-HttpReady([string]$Name, [string]$Url, [int]$LimitSec) {
    for ($i = 0; $i -lt $LimitSec; $i += 2) {
        if (Test-HttpOk $Url 3) {
            Write-Ok "$Name san sang sau ${i}s"
            return $true
        }
        if ((Get-ServicePid $Name) -eq 0) {
            Write-Fail "$Name da thoat. 15 dong cuoi log:"
            $logPath = Join-Path $LogDir "$Name.log"
            if (Test-Path $logPath) {
                Get-Content -Path $logPath -Tail 15 | ForEach-Object { Write-Host "      $_" }
            }
            return $false
        }
        Start-Sleep -Seconds 2
    }
    Write-Warn "$Name chua tra loi sau ${LimitSec}s, van de chay; xem data\logs\$Name.log"
    return $false
}

function Stop-BgService([string]$Name) {
    $procId = Get-ServicePid $Name
    if ($procId -le 0) { return }
    # taskkill /T tat toan bo cay tien trinh (cmd -> uv -> uvicorn/node), tuong duong kill -TERM -- -$pid
    Invoke-Native { & taskkill.exe /PID $procId /T /F 2>&1 | Out-Null }
    Remove-Item -Force (Join-Path $RunDir "$Name.pid") -ErrorAction SilentlyContinue
    Write-Ok "da tat $Name"
}

function Test-Prerequisites {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Die "Chua cai 'uv'. Cai bang PowerShell: irm https://astral.sh/uv/install.ps1 | iex"
    }
    if (-not (Test-Path (Join-Path $Root ".venv"))) {
        Die "Chua co .venv. Chay: uv sync --group embed"
    }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Die "Chua cai Node.js / npm. Cai bang: winget install --id OpenJS.NodeJS.LTS -e"
    }
}

function Test-Postgres {
    Write-Step "Postgres"
    $dbUrl = Get-EnvValue "DATABASE_URL"
    if (-not $dbUrl) { Die "Thieu DATABASE_URL trong .env" }

    # Dung psycopg qua uv de kiem tra ket noi (khong phu thuoc pg_isready trong PATH Windows)
    $pingOut = Invoke-Native { & uv run --no-sync python -c "import os, psycopg; from dotenv import load_dotenv; load_dotenv('.env'); conn = psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=4); conn.close(); print('PG_OK')" 2>&1 }
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "Khong ket noi duoc Postgres theo DATABASE_URL trong .env."
        Write-Host "      Kiem tra dich vu PostgreSQL trong Services (hoac chay Docker: docker compose --env-file .env -f infra/docker-compose.yml up -d)."
        exit 1
    }
    Write-Ok "Postgres ket noi duoc"

    $migOut = Invoke-Native { & uv run --no-sync python -m eventrank.common.db status 2>&1 }
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "Khong doc duoc trang thai migration:"
        $migOut | ForEach-Object { Write-Host "      $_" }
        exit 1
    }
    $issues = $migOut | Where-Object { $_ -match '^\s*(pending|modified|missing)\b' }
    if ($issues) {
        Write-Warn "Co migration chua ap hoac bi sua (khong tu ap):"
        $issues | ForEach-Object { Write-Host "      $_" }
        Write-Warn "Chay: uv run --group embed python -m eventrank.common.db migrate"
    } else {
        Write-Ok "Migration da ap du"
    }
}

function Ensure-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return $false }
    Invoke-Native { & docker info 2>&1 | Out-Null }
    if ($LASTEXITCODE -eq 0) { return $true }
    if (Test-Path $DockerDesktopExe) {
        Write-Warn "Docker chua chay, dang mo Docker Desktop (cho toi da 120s)..."
        Start-Process -FilePath $DockerDesktopExe -ErrorAction SilentlyContinue
        for ($i = 0; $i -lt 120; $i += 5) {
            Invoke-Native { & docker info 2>&1 | Out-Null }
            if ($LASTEXITCODE -eq 0) { return $true }
            Start-Sleep -Seconds 5
        }
    }
    return $false
}

function Start-QdrantService {
    Write-Step "Qdrant (Hoi dap RAG)"
    if (-not $UseQdrant) {
        Write-Warn "bo qua (-NoQdrant / QDRANT=0): Hoi dap se chi dung BM25"
        return
    }
    if (Test-HttpOk "http://127.0.0.1:6333/readyz" 3) {
        Write-Ok "Qdrant da chay san · http://localhost:6333/dashboard"
        return
    }
    if (-not (Ensure-Docker)) {
        Write-Warn "Khong co Docker: bo qua Qdrant. Bat Docker Desktop roi chay: docker compose -f infra/docker-compose.rag.yml up -d"
        return
    }
    $qLog = Join-Path $LogDir "qdrant.log"
    Invoke-Native { & docker compose -f infra/docker-compose.rag.yml up -d *> $qLog }
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "docker compose loi, xem data\logs\qdrant.log"
        return
    }
    for ($i = 0; $i -lt 60; $i += 2) {
        if (Test-HttpOk "http://127.0.0.1:6333/readyz" 3) {
            Write-Ok "Qdrant san sang · http://localhost:6333/dashboard"
            return
        }
        Start-Sleep -Seconds 2
    }
    Write-Warn "Qdrant chua san sang sau 60s, xem: docker compose -f infra/docker-compose.rag.yml logs"
}

function Get-UvRunFlag {
    # Neu .venv da cai PyTorch CUDA (torch-*+cu*.dist-info), dung --no-sync de uv run khong ghi de ve torch+cpu theo pyproject.toml
    $cudaDist = Get-ChildItem -Path (Join-Path $Root ".venv\Lib\site-packages") -Directory -Filter "torch-*+cu*.dist-info" -ErrorAction SilentlyContinue
    if ($cudaDist) { return "--no-sync" }
    return "--group embed"
}

function Start-CrawlerService {
    Write-Step "Crawler 8 bao"
    if (-not $UseCrawler) {
        Write-Warn "bo qua (-NoCrawler / CRAWLER=0)"
        return
    }
    if (-not (Get-EnvValue "CRAWLER_USER_AGENT")) {
        Write-Warn "bo qua: .env thieu CRAWLER_USER_AGENT (xem .env.example)"
        return
    }
    $uvFlag = Get-UvRunFlag
    $cmd = "set CRAWLER_DB_SINK=1&& uv run --env-file .env $uvFlag uvicorn api.main:app --host 127.0.0.1 --port 8002 --workers 1"
    if (-not (Start-BgService "crawler" $cmd)) { return }
    if (-not (Wait-HttpReady "crawler" "http://127.0.0.1:8002/health" 90)) { return }
    Start-Sleep -Seconds 2
    try {
        $sched = Invoke-RestMethod -Uri "http://127.0.0.1:8002/crawl/schedule" -TimeoutSec 5
        if ($sched.active_job_id) {
            Write-Ok ("Crawler dang cao (job " + $sched.active_job_id.Substring(0, [Math]::Min(8, $sched.active_job_id.Length)) + ")")
        } elseif (-not $sched.enabled) {
            Write-Ok "Crawler dang TAT lich cao (bat trong /admin/cai-dat)"
        } else {
            Write-Ok ("Crawler dang cho luot ke tiep luc " + $sched.next_run_at)
        }
    } catch { }
}

function Start-ApiService {
    Write-Step "API backend"
    $uvFlag = Get-UvRunFlag
    if ($uvFlag -eq "--no-sync") {
        Write-Ok "Phat hien PyTorch CUDA trong .venv -> dung --no-sync de giu GPU"
    }
    $cmd = "uv run $uvFlag uvicorn apps.api.main:app --host 127.0.0.1 --port $ApiPort --reload --reload-dir src --reload-dir apps/api"
    if (Start-BgService "api" $cmd) {
        # /api/health chi tra loi khi API da nap xong; /api/trending tra 503 khi DB chua co su kien (may moi cai)
        if ((Wait-HttpReady "api" "http://127.0.0.1:$ApiPort/api/health" 240) -and
            -not (Test-HttpOk "http://127.0.0.1:$ApiPort/api/trending" 5)) {
            Write-Warn "Chua co su kien: bang xu huong tu hien sau khi cao xong va worker chay xong vong dau."
        }
    }
}

function Start-WebService {
    Write-Step "Web frontend ($WebDir)"
    $webFull = Join-Path $Root $WebDir
    if (-not (Test-Path $webFull)) { Write-Fail "Khong co thu muc $WebDir"; return }
    if (-not (Test-Path (Join-Path $webFull "node_modules"))) {
        Write-Fail "Chua cai thu vien web: cd $WebDir && npm ci"
        return
    }
    $cmd = "cd /d `"$webFull`" && npm run dev -- --host $WebHost --port 5173 --strictPort"
    if (Start-BgService "web" $cmd) {
        [void](Wait-HttpReady "web" "http://127.0.0.1:5173/" 60)
    }
}

function Start-WorkerService {
    Write-Step "Worker (bai moi -> su kien, 5 phut/vong)"
    $free = Get-FreeRamMB
    if ($WorkerMode -eq "0") {
        Write-Warn 'bo qua (-NoWorker / WORKER=0). Chay tay 1 vong: uv run --group embed --with pyvi python -m eventrank.serving.worker --once'
        return
    }
    if ($WorkerMode -eq "auto" -and $free -gt 0 -and $free -lt $WorkerMinFreeMB) {
        Write-Warn "bo qua: RAM trong $free MB < $WorkerMinFreeMB MB (1 vong worker can ~2.2 GB). Dung -ForceWorker de ep bat."
        return
    }
    $uvFlag = Get-UvRunFlag
    $cmd = "uv run $uvFlag --with pyvi python -m eventrank.serving.worker --loop"
    [void](Start-BgService "worker" $cmd)
}

function Show-Summary {
    Write-Step "Tinh trang"
    foreach ($name in $Services) {
        $procId = Get-ServicePid $name
        if ($procId -gt 0) {
            Write-Host ("  {0,-9} {1,-6} {2,-38} data\logs\{0}.log" -f $name, "chay", (Get-ServiceUrl $name)) -ForegroundColor Green
        } else {
            Write-Host ("  {0,-9} {1,-6}" -f $name, "tat") -ForegroundColor DarkGray
        }
    }
    if (Test-HttpOk "http://127.0.0.1:6333/readyz" 2) {
        Write-Host ("  {0,-9} {1,-6} {2}" -f "qdrant", "chay", "http://localhost:6333/dashboard") -ForegroundColor Green
    } else {
        Write-Host ("  {0,-9} {1,-6}" -f "qdrant", "tat") -ForegroundColor DarkGray
    }
    if ((Test-PortListening 5432) -or (Test-PortListening 5433)) {
        $pgPort = if (Test-PortListening 5432) { 5432 } else { 5433 }
        Write-Host ("  {0,-9} {1,-6} localhost:{2}" -f "postgres", "chay", $pgPort) -ForegroundColor Green
    } else {
        Write-Host ("  {0,-9} {1,-6}" -f "postgres", "tat") -ForegroundColor DarkGray
    }
    Write-Host ("  RAM trong: {0} MB" -f (Get-FreeRamMB))
}

function Invoke-Down {
    Write-Step "Tat cac dich vu da bat"
    for ($i = $Services.Count - 1; $i -ge 0; $i--) {
        Stop-BgService $Services[$i]
    }
    if ($DoStopQdrant -and (Get-Command docker -ErrorAction SilentlyContinue)) {
        Invoke-Native { & docker compose -f infra/docker-compose.rag.yml stop 2>&1 | Out-Null }
        if ($LASTEXITCODE -eq 0) { Write-Ok "da dung Qdrant" }
    } else {
        Write-Ok "Qdrant va Postgres van chay (them -StopQdrant de dung ca Qdrant)"
    }
}

function Invoke-Up {
    if (-not (Test-Path $EnvFile)) {
        Die "Chua co file .env: Copy-Item .env.example .env roi dien thong so (xem docs\huong-dan-chay.md)"
    }
    Test-Prerequisites
    New-Item -ItemType Directory -Force -Path $LogDir, $RunDir | Out-Null

    Write-Step ("RAM trong luc bat dau: {0} MB" -f (Get-FreeRamMB))
    Test-Postgres
    Start-QdrantService
    Start-CrawlerService
    Start-ApiService
    Start-WebService
    Start-WorkerService
    Show-Summary

    if ($DoDetach) {
        Write-Step "Cac dich vu dang chay nen. Tat bang: .\infra\chay-tat-ca.cmd down"
        return
    }

    Write-Step "Mo trinh duyet: http://localhost:5173  |  Bam Ctrl+C de tat crawler, API, web, worker."
    $reported = @{}
    try {
        while ($true) {
            Start-Sleep -Seconds 5
            foreach ($name in $Started) {
                if ((Get-ServicePid $name) -eq 0 -and -not $reported.ContainsKey($name)) {
                    $reported[$name] = $true
                    Write-Fail "$name vua dung. 15 dong cuoi data\logs\$name.log:"
                    $logPath = Join-Path $LogDir "$name.log"
                    if (Test-Path $logPath) {
                        Get-Content -Path $logPath -Tail 15 | ForEach-Object { Write-Host "      $_" }
                    }
                }
            }
        }
    } finally {
        Write-Host ""
        Invoke-Down
    }
}

switch ($Action) {
    "up"     { Invoke-Up }
    "down"   { New-Item -ItemType Directory -Force -Path $RunDir | Out-Null; Invoke-Down }
    "status" { New-Item -ItemType Directory -Force -Path $RunDir | Out-Null; Show-Summary }
    "help"   { Show-Help }
}
