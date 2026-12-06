from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STACKPILOT_", env_file=".env", extra="ignore")

    app_name: str = "StackPilot"
    environment: str = "development"
    secret_key: str = "dev-only-change-me"
    access_token_expire_minutes: int = 60 * 24

    database_url: str = "sqlite+aiosqlite:///./data/stackpilot.db"
    data_dir: str = "./data"
    managed_apps_dir: str = "./data/apps"
    file_workspace_dir: str = "./data/files"
    backup_dir: str = "./data/backups"
    host_proc_dir: str = ""
    host_sys_dir: str = ""
    host_log_dir: str = ""
    host_docker_volumes_dir: str = ""
    host_root_dir: str = ""
    compose_host_write_enabled: bool = False
    compose_scan_roots: str = ""

    public_host: str = "127.0.0.1"
    http_port: int = 8080
    docker_timeout: int = 20
    system_terminal_shell: str = ""
    system_terminal_cwd: str = ""
    system_terminal_max_sessions: int = 2
    vps_ssh_run_as_user: str = ""
    sing_box_plus_inventory_path: str = ""
    sing_box_plus_script_path: str = ""
    openclash_https_gateway_origin: str | None = None
    mcp_token: str = ""

    def ensure_directories(self) -> None:
        for raw_path in (self.data_dir, self.managed_apps_dir, self.file_workspace_dir, self.backup_dir):
            Path(raw_path).mkdir(parents=True, exist_ok=True)

    @property
    def sqlite_path(self) -> Path | None:
        prefix = "sqlite+aiosqlite:///"
        if not self.database_url.startswith(prefix):
            return None
        raw = self.database_url[len(prefix) :]
        return Path(raw)

    @property
    def public_origin(self) -> str:
        return f"http://{self.public_host}:{self.http_port}"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.environment.lower() == "production" and settings.secret_key == "dev-only-change-me":
        raise RuntimeError("STACKPILOT_SECRET_KEY must be set in production")
    settings.ensure_directories()
    return settings


settings = get_settings()
