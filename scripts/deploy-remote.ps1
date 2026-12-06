param(
  [string]$HostName = "192.168.1.10",
  [string]$User = "opsuser",
  [string]$RemoteDir = "/opt/stackpilot-prod",
  [string]$DataDir = "/opt/stackpilot-prod/data",
  [int]$Port = 32180,
  [string]$ServiceName = "stackpilot",
  [string]$SingBoxInventoryPath = "",
  [string]$SingBoxScriptPath = "",
  [string]$SudoPassword = $env:STACKPILOT_SUDO_PASSWORD,
  [switch]$UserService
)

$ErrorActionPreference = "Stop"
$target = "$User@$HostName"
$workspace = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$staging = Join-Path $env:TEMP ("stackpilot-host-deploy-" + [guid]::NewGuid().ToString("N"))
$archive = Join-Path $env:TEMP "stackpilot-host-deploy.tar.gz"
$installer = Join-Path $env:TEMP ("stackpilot-host-install-" + [guid]::NewGuid().ToString("N") + ".sh")
$secretBytes = New-Object byte[] 48
[System.Security.Cryptography.RandomNumberGenerator]::Fill($secretBytes)
$generatedSecret = -join ($secretBytes | ForEach-Object { $_.ToString("x2") })
$runAsRoot = if ($UserService) { "false" } else { "true" }
$parentWorkspaceRoot = Split-Path (Split-Path $workspace -Parent) -Parent
$defaultSingBoxInventoryPath = Join-Path $parentWorkspaceRoot "Sing-Box-Plus\ops\servers.local.json"
if ([string]::IsNullOrWhiteSpace($SingBoxInventoryPath) -and (Test-Path -LiteralPath $defaultSingBoxInventoryPath)) {
  $SingBoxInventoryPath = $defaultSingBoxInventoryPath
}
$defaultSingBoxScriptPath = Join-Path $parentWorkspaceRoot "Sing-Box-Plus\sing-box-plus.sh"
if ([string]::IsNullOrWhiteSpace($SingBoxScriptPath) -and (Test-Path -LiteralPath $defaultSingBoxScriptPath)) {
  $SingBoxScriptPath = $defaultSingBoxScriptPath
}

try {
  Push-Location (Join-Path $workspace "frontend")
  npm install
  npm run build
  Pop-Location

  New-Item -ItemType Directory -Force -Path $staging | Out-Null
  robocopy $workspace $staging /E /XD .git .venv .pytest_cache .codex-audit data frontend\node_modules frontend\dist /XF .env *.pyc | Out-Null
  if ($LASTEXITCODE -gt 7) { throw "robocopy failed with exit code $LASTEXITCODE" }

  $frontendTarget = Join-Path $staging "app\static\dist"
  if (Test-Path $frontendTarget) { Remove-Item $frontendTarget -Recurse -Force }
  New-Item -ItemType Directory -Force -Path $frontendTarget | Out-Null
  robocopy (Join-Path $workspace "frontend\dist") $frontendTarget /E | Out-Null
  if ($LASTEXITCODE -gt 7) { throw "frontend dist copy failed with exit code $LASTEXITCODE" }

  if (-not [string]::IsNullOrWhiteSpace($SingBoxInventoryPath) -and (Test-Path -LiteralPath $SingBoxInventoryPath)) {
    $inventory = Get-Content -Raw -LiteralPath $SingBoxInventoryPath | ConvertFrom-Json
    $safeServers = @()
    foreach ($server in @($inventory.servers)) {
      $safeServers += [ordered]@{
        name = $server.name
        ip = $server.ip
        sshUser = $server.sshUser
        sshPort = $server.sshPort
        region = $server.region
        expectedNodeHost = $server.expectedNodeHost
        subscriptionScheme = $server.subscriptionScheme
        subscriptionHost = $server.subscriptionHost
        notes = $server.notes
        blockedDomains = $server.blockedDomains
      }
    }
    $safeInventory = [ordered]@{
      defaults = [ordered]@{
        sshUser = $inventory.defaults.sshUser
        sshOptions = $inventory.defaults.sshOptions
        blockedDomains = $inventory.defaults.blockedDomains
      }
      servers = $safeServers
    }
    $inventoryTarget = Join-Path $staging "deploy\sing-box-plus"
    New-Item -ItemType Directory -Force -Path $inventoryTarget | Out-Null
    $safeInventory | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $inventoryTarget "servers.local.json") -Encoding utf8
  }
  if (-not [string]::IsNullOrWhiteSpace($SingBoxScriptPath) -and (Test-Path -LiteralPath $SingBoxScriptPath)) {
    $scriptTarget = Join-Path $staging "deploy\sing-box-plus"
    New-Item -ItemType Directory -Force -Path $scriptTarget | Out-Null
    Copy-Item -LiteralPath $SingBoxScriptPath -Destination (Join-Path $scriptTarget "sing-box-plus.sh") -Force
  }

  if (Test-Path $archive) { Remove-Item $archive -Force }
  tar -czf $archive -C $staging .

  $remoteScript = @"
set -euo pipefail

REMOTE_DIR='$RemoteDir'
DATA_DIR='$DataDir'
PORT='$Port'
SERVICE_NAME='$ServiceName'
PUBLIC_HOST='$HostName'
GENERATED_SECRET='$generatedSecret'
RUN_AS_ROOT='$runAsRoot'
DEPLOY_USER='$User'
ARCHIVE='/tmp/stackpilot-host-deploy.tar.gz'

SUDO_PASSWORD=""
if [ -n "`${STACKPILOT_SUDO_PASSWORD_B64:-}" ]; then
  SUDO_PASSWORD="`$(printf '%s' "`$STACKPILOT_SUDO_PASSWORD_B64" | base64 -d)"
fi

sudo_cmd() {
  if [ "`$(id -u)" -eq 0 ]; then
    "`$@"
  elif [ -n "`$SUDO_PASSWORD" ]; then
    printf '%s\n' "`$SUDO_PASSWORD" | sudo -S -p '' "`$@"
  else
    sudo "`$@"
  fi
}

mkdir -p "`$REMOTE_DIR" "`$DATA_DIR"
cd "`$REMOTE_DIR"
tar -xzf "`$ARCHIVE"
rm -f "`$ARCHIVE"

export PATH="`$HOME/.local/bin:`$PATH"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="`$HOME/.local/bin:`$PATH"
fi
UV_BIN="`$(command -v uv)"

if [ "`$RUN_AS_ROOT" = "true" ]; then
  sudo_cmd systemctl stop "`$SERVICE_NAME.service" >/dev/null 2>&1 || true
  sudo_cmd rm -rf .venv
  sudo_cmd "`$UV_BIN" venv --python python3 .venv
  sudo_cmd "`$UV_BIN" pip install --python .venv/bin/python -r requirements.txt
else
  systemctl --user stop "`$SERVICE_NAME.service" >/dev/null 2>&1 || true
  rm -rf .venv
  "`$UV_BIN" venv --python python3 .venv
  "`$UV_BIN" pip install --python .venv/bin/python -r requirements.txt
fi

touch .env
set_env() {
  key="`$1"
  value="`$2"
  if grep -q "^`$key=" .env; then
    sed -i "s|^`$key=.*|`$key=`$value|" .env
  else
    printf '%s=%s\n' "`$key" "`$value" >> .env
  fi
}

if ! grep -q '^STACKPILOT_SECRET_KEY=' .env; then
  printf 'STACKPILOT_SECRET_KEY=%s\n' "`$GENERATED_SECRET" >> .env
fi

DOCKER_ROOT="`$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || printf '/var/lib/docker')"
set_env STACKPILOT_ENVIRONMENT production
set_env STACKPILOT_PUBLIC_HOST "`$PUBLIC_HOST"
set_env STACKPILOT_HTTP_PORT "`$PORT"
set_env STACKPILOT_DATA_DIR "`$DATA_DIR"
set_env STACKPILOT_DATABASE_URL "sqlite+aiosqlite:///`$DATA_DIR/stackpilot.db"
set_env STACKPILOT_MANAGED_APPS_DIR "`$DATA_DIR/apps"
set_env STACKPILOT_FILE_WORKSPACE_DIR "`$DATA_DIR/files"
set_env STACKPILOT_BACKUP_DIR "`$DATA_DIR/backups"
set_env STACKPILOT_FRONTEND_DIR "`$REMOTE_DIR/app/static/dist"
set_env STACKPILOT_HOST_PROC_DIR /proc
set_env STACKPILOT_HOST_SYS_DIR /sys
set_env STACKPILOT_HOST_LOG_DIR /var/log
set_env STACKPILOT_HOST_DOCKER_VOLUMES_DIR "`$DOCKER_ROOT/volumes"
set_env STACKPILOT_HOST_ROOT_DIR /
set_env STACKPILOT_COMPOSE_HOST_WRITE_ENABLED true
if [ -f "`$REMOTE_DIR/deploy/sing-box-plus/servers.local.json" ]; then
  if [ "`$RUN_AS_ROOT" = "true" ]; then
    sudo_cmd mkdir -p "`$DATA_DIR/sing-box-plus"
    if [ ! -f "`$DATA_DIR/sing-box-plus/servers.local.json" ]; then
      sudo_cmd cp "`$REMOTE_DIR/deploy/sing-box-plus/servers.local.json" "`$DATA_DIR/sing-box-plus/servers.local.json"
    fi
    sudo_cmd chmod 0600 "`$DATA_DIR/sing-box-plus/servers.local.json"
  else
    mkdir -p "`$DATA_DIR/sing-box-plus"
    if [ ! -f "`$DATA_DIR/sing-box-plus/servers.local.json" ]; then
      cp "`$REMOTE_DIR/deploy/sing-box-plus/servers.local.json" "`$DATA_DIR/sing-box-plus/servers.local.json"
    fi
    chmod 0600 "`$DATA_DIR/sing-box-plus/servers.local.json"
  fi
  set_env STACKPILOT_SING_BOX_PLUS_INVENTORY_PATH "`$DATA_DIR/sing-box-plus/servers.local.json"
fi
if [ -f "`$REMOTE_DIR/deploy/sing-box-plus/sing-box-plus.sh" ]; then
  if [ "`$RUN_AS_ROOT" = "true" ]; then
    sudo_cmd mkdir -p "`$DATA_DIR/sing-box-plus"
    sudo_cmd cp "`$REMOTE_DIR/deploy/sing-box-plus/sing-box-plus.sh" "`$DATA_DIR/sing-box-plus/sing-box-plus.sh"
    sudo_cmd chmod 0700 "`$DATA_DIR/sing-box-plus/sing-box-plus.sh"
  else
    mkdir -p "`$DATA_DIR/sing-box-plus"
    cp "`$REMOTE_DIR/deploy/sing-box-plus/sing-box-plus.sh" "`$DATA_DIR/sing-box-plus/sing-box-plus.sh"
    chmod 0700 "`$DATA_DIR/sing-box-plus/sing-box-plus.sh"
  fi
  set_env STACKPILOT_SING_BOX_PLUS_SCRIPT_PATH "`$DATA_DIR/sing-box-plus/sing-box-plus.sh"
fi

if [ "`$RUN_AS_ROOT" = "true" ]; then
  set_env STACKPILOT_VPS_SSH_RUN_AS_USER "`$DEPLOY_USER"
else
  set_env STACKPILOT_VPS_SSH_RUN_AS_USER ""
fi

if docker container inspect stackpilot-prod-app >/dev/null 2>&1; then
  if docker inspect -f '{{.State.Running}}' stackpilot-prod-app 2>/dev/null | grep -q true; then
    docker stop stackpilot-prod-app >/dev/null
  fi
  if [ ! -f "`$DATA_DIR/stackpilot.db" ]; then
    docker cp stackpilot-prod-app:/data/. "`$DATA_DIR" >/dev/null 2>&1 || true
  fi
fi

if [ "`$RUN_AS_ROOT" = "true" ]; then
  systemctl --user disable --now "`$SERVICE_NAME.service" >/dev/null 2>&1 || true
  TMP_SERVICE="`$(mktemp)"
  cat > "`$TMP_SERVICE" <<UNIT
[Unit]
Description=StackPilot server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=`$REMOTE_DIR
EnvironmentFile=`$REMOTE_DIR/.env
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=`$REMOTE_DIR/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port `$PORT
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

  sudo_cmd install -m 0644 "`$TMP_SERVICE" "/etc/systemd/system/`$SERVICE_NAME.service"
  rm -f "`$TMP_SERVICE"
  sudo_cmd systemctl daemon-reload
  sudo_cmd systemctl enable "`$SERVICE_NAME.service"
  sudo_cmd systemctl restart "`$SERVICE_NAME.service"
else
  sudo_cmd systemctl disable --now "`$SERVICE_NAME.service" >/dev/null 2>&1 || true
  SERVICE_DIR="`$HOME/.config/systemd/user"
  SERVICE_FILE="`$SERVICE_DIR/`$SERVICE_NAME.service"
  mkdir -p "`$SERVICE_DIR"
  cat > "`$SERVICE_FILE" <<UNIT
[Unit]
Description=StackPilot server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=`$REMOTE_DIR
EnvironmentFile=`$REMOTE_DIR/.env
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=`$REMOTE_DIR/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port `$PORT
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT

  systemctl --user daemon-reload
  systemctl --user enable "`$SERVICE_NAME.service"
  systemctl --user restart "`$SERVICE_NAME.service"
fi

for attempt in 1 2 3 4 5; do
  if curl -fsS "http://127.0.0.1:`$PORT/api/health" >/tmp/stackpilot-health.json; then
    cat /tmp/stackpilot-health.json
    echo
    break
  fi
  sleep 2
done

curl -fsS "http://127.0.0.1:`$PORT/api/health" >/dev/null
if docker container inspect stackpilot-prod-app >/dev/null 2>&1; then
  docker rm stackpilot-prod-app >/dev/null 2>&1 || true
fi

if [ "`$RUN_AS_ROOT" = "true" ]; then
  sudo_cmd systemctl --no-pager --full status "`$SERVICE_NAME.service" | sed -n '1,18p'
else
  systemctl --user --no-pager --full status "`$SERVICE_NAME.service" | sed -n '1,18p'
fi
"@

  Set-Content -Path $installer -Value $remoteScript -NoNewline -Encoding utf8
  ssh $target "mkdir -p '$RemoteDir'"
  scp $archive "$target`:/tmp/stackpilot-host-deploy.tar.gz"
  scp $installer "$target`:/tmp/stackpilot-host-install.sh"
  if ($SudoPassword) {
    $sudoPasswordB64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($SudoPassword))
    ssh $target "sed -i 's/\r$//' /tmp/stackpilot-host-install.sh && STACKPILOT_SUDO_PASSWORD_B64='$sudoPasswordB64' bash /tmp/stackpilot-host-install.sh && rm -f /tmp/stackpilot-host-install.sh"
  } else {
    ssh $target "sed -i 's/\r$//' /tmp/stackpilot-host-install.sh && bash /tmp/stackpilot-host-install.sh && rm -f /tmp/stackpilot-host-install.sh"
  }
} finally {
  if ((Get-Location).Path -like "*\frontend") {
    Pop-Location
  }
  if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
  if (Test-Path $installer) { Remove-Item $installer -Force }
}
