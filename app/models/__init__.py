from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.utcnow()


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(1024), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="admin", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Server(Base):
    __tablename__ = "servers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=22, nullable=False)
    auth_type: Mapped[str] = mapped_column(String(40), default="local-docker-socket", nullable=False)
    ssh_user: Mapped[str] = mapped_column(String(80), default="root", nullable=False)
    provider: Mapped[str | None] = mapped_column(String(80), nullable=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    environment: Mapped[str] = mapped_column(String(40), default="prod", nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="unchecked", nullable=False)
    ssh_status: Mapped[str] = mapped_column(String(40), default="unchecked", nullable=False)
    ssh_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sing_box_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    sing_box_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    nginx_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    nginx_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    certificate_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    load_15m: Mapped[str | None] = mapped_column(String(40), nullable=True)
    memory_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    disk_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subscription_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    subscription_healthy: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    subscription_status: Mapped[str] = mapped_column(String(40), default="unchecked", nullable=False)
    public_endpoint: Mapped[str | None] = mapped_column(String(500), nullable=True)
    subscription_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    subscription_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subscription_scheme: Mapped[str | None] = mapped_column(String(20), nullable=True)
    expected_node_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sni: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rathole_endpoint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tunnel_mode: Mapped[str | None] = mapped_column(String(80), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    install_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    os: Mapped[str | None] = mapped_column(String(120), nullable=True)
    arch: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ServerCredential(Base):
    __tablename__ = "server_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id"), unique=True, index=True, nullable=False)
    auth_type: Mapped[str] = mapped_column(String(40), default="ssh-key", nullable=False)
    username: Mapped[str] = mapped_column(String(80), default="root", nullable=False)
    encrypted_private_key: Mapped[str] = mapped_column(Text, nullable=False)
    passphrase_secret_ref: Mapped[str | None] = mapped_column(String(240), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(160), nullable=True)
    host_key_fingerprint: Mapped[str | None] = mapped_column(String(160), nullable=True)
    host_key_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="pending_verification", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ServerCapability(Base):
    __tablename__ = "server_capabilities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id"), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    version: Mapped[str | None] = mapped_column(String(120), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ServerNetworkProfile(Base):
    __tablename__ = "server_network_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id"), unique=True, index=True, nullable=False)
    sing_box_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    sing_box_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    nginx_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    nginx_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    certificate_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    public_endpoint: Mapped[str | None] = mapped_column(String(500), nullable=True)
    subscription_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    subscription_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subscription_scheme: Mapped[str | None] = mapped_column(String(20), nullable=True)
    expected_node_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sni: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rathole_endpoint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tunnel_mode: Mapped[str | None] = mapped_column(String(80), nullable=True)
    detected_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class AppInstance(Base):
    __tablename__ = "app_instances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    server_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    app_key: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[str] = mapped_column(String(80), nullable=False)
    compose_project: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    install_path: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="installing", nullable=False)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    container_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    host_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class AppTemplateRecord(Base):
    __tablename__ = "app_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    image: Mapped[str] = mapped_column(String(240), nullable=False)
    version: Mapped[str] = mapped_column(String(80), nullable=False)
    default_port: Mapped[int] = mapped_column(Integer, nullable=False)
    container_port: Mapped[int] = mapped_column(Integer, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(20), default="medium", nullable=False)
    capabilities: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    volumes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="enabled", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class OpsTask(Base):
    __tablename__ = "ops_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    server_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("ops_batches.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    task_type: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(20), default="low", nullable=False)
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    confirmations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class OpsBatch(Base):
    __tablename__ = "ops_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    target_scope: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    operation_type: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(20), default="low", nullable=False)
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    confirmation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    concurrency: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class OpsBatchTarget(Base):
    __tablename__ = "ops_batch_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("ops_batches.id"), index=True, nullable=False)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stdout_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    stderr_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Backup(Base):
    __tablename__ = "backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    server_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    target_type: Mapped[str] = mapped_column(String(80), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    name: Mapped[str] = mapped_column(String(220), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="available", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class BackupSchedule(Base):
    __tablename__ = "backup_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    target_type: Mapped[str] = mapped_column(String(80), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="enabled", nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class FileFavorite(Base):
    __tablename__ = "file_favorites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    path: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Plugin(Base):
    __tablename__ = "plugins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="available", nullable=False)
    permissions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    ai_callable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="unchecked", nullable=False)
    node_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    check_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)
