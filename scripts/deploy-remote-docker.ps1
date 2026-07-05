param(
  [string]$HostName = "192.168.1.100",
  [string]$User = "luwei",
  [string]$RemoteDir = "/home/luwei/stackpilot-prod",
  [int]$Port = 32180
)

$ErrorActionPreference = "Stop"
$target = "$User@$HostName"
$workspace = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$staging = Join-Path $env:TEMP ("stackpilot-deploy-" + [guid]::NewGuid().ToString("N"))
$archive = Join-Path $env:TEMP "stackpilot-deploy.tar.gz"
$secretBytes = New-Object byte[] 48
[System.Security.Cryptography.RandomNumberGenerator]::Fill($secretBytes)
$generatedSecret = -join ($secretBytes | ForEach-Object { $_.ToString("x2") })

ssh $target "docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}'; docker compose ls; docker network ls; docker volume ls; ss -tuln | sed -n '1,140p'"
New-Item -ItemType Directory -Force -Path $staging | Out-Null
robocopy $workspace $staging /E /XD .git .venv .pytest_cache data frontend\node_modules frontend\dist /XF .env *.pyc | Out-Null
if ($LASTEXITCODE -gt 7) { throw "robocopy failed with exit code $LASTEXITCODE" }
if (Test-Path $archive) { Remove-Item $archive -Force }
tar -czf $archive -C $staging .
ssh $target "mkdir -p '$RemoteDir'"
scp $archive "$target`:/tmp/stackpilot-deploy.tar.gz"
ssh $target "cd '$RemoteDir' && tar -xzf /tmp/stackpilot-deploy.tar.gz && rm -f /tmp/stackpilot-deploy.tar.gz"
ssh $target "cd '$RemoteDir' && if [ ! -f .env ]; then printf 'STACKPILOT_SECRET_KEY=%s\nSTACKPILOT_PUBLIC_HOST=$HostName\nSTACKPILOT_HTTP_PORT=$Port\n' '$generatedSecret' > .env; fi"
ssh $target "cd '$RemoteDir' && grep -q '^STACKPILOT_HOST_LOG_PATH=' .env || printf 'STACKPILOT_HOST_LOG_PATH=/var/log\n' >> .env"
$volumeEnvCommand = "cd '$RemoteDir' && volume_path=`$(docker info --format '{{.DockerRootDir}}')/volumes; grep -v '^STACKPILOT_DOCKER_VOLUMES_HOST_PATH=' .env > .env.tmp; printf 'STACKPILOT_DOCKER_VOLUMES_HOST_PATH=%s\n' `$volume_path >> .env.tmp; mv .env.tmp .env"
ssh $target $volumeEnvCommand
ssh $target "cd '$RemoteDir' && docker compose -p stackpilot-prod up -d --build"
ssh $target "cd '$RemoteDir' && docker compose -p stackpilot-prod ps && docker volume inspect stackpilot-prod_data >/dev/null && docker network inspect stackpilot-prod_net >/dev/null"
Remove-Item $staging -Recurse -Force
