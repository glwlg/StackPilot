from __future__ import annotations

import posixpath
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from app.services import app_mounts
from app.services.target_service import TargetScope


class AppRuntimeOptions(BaseModel):
    host_pid: bool = False
    docker_socket: bool = False
    host_mnt: bool = False
    host_network: bool = False


class AppTemplateMount(BaseModel):
    type: Literal["bind", "volume"]
    source: str = Field(..., min_length=1, max_length=4096)
    destination: str = Field(..., min_length=1, max_length=4096)
    read_only: bool = False
    description: str = Field(default="", max_length=240)


class InstallAppRequest(BaseModel):
    target_scope: TargetScope
    app_key: str = Field(..., min_length=1, max_length=80)
    name: str = Field(default="", max_length=160)
    host_port: int = Field(..., ge=1024, le=65535)
    data_path: str = Field(default="", max_length=240)
    data_volume_name: str = Field(default="", max_length=160)
    registry_config_dir: str = Field(default="", max_length=4096)
    environment: dict[str, str] = Field(default_factory=dict)
    runtime_options: AppRuntimeOptions = Field(default_factory=AppRuntimeOptions)
    mounts: list[AppTemplateMount] | None = Field(default=None, max_length=100)
    template_revision: str | None = Field(default=None, min_length=64, max_length=64)


class AppEnvironmentField(BaseModel):
    key: str = Field(..., min_length=1, max_length=120, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    label: str = Field(..., min_length=1, max_length=160)
    type: Literal["text", "password"] = "text"
    required: bool = False


class AppTemplateRequest(BaseModel):
    key: str = Field(..., min_length=2, max_length=80, pattern="^[a-z0-9][a-z0-9-]*$")
    name: str = Field(..., min_length=1, max_length=160)
    category: str = Field(default="自定义", max_length=80)
    description: str = Field(..., min_length=1, max_length=1000)
    image: str = Field(..., min_length=1, max_length=240)
    version: str = Field(default="latest", max_length=80)
    default_port: int = Field(..., ge=1024, le=65535)
    container_port: int = Field(..., ge=1, le=65535)
    risk_level: str = Field(default="medium", pattern="^(low|medium|high)$")
    capabilities: list[str] = Field(default_factory=list, max_length=50)
    volumes: list[str] = Field(default_factory=list, max_length=30)
    mounts: list[AppTemplateMount] = Field(default_factory=list, max_length=100)
    environment_fields: list[AppEnvironmentField] = Field(default_factory=list, max_length=100)
    runtime_options: AppRuntimeOptions = Field(default_factory=AppRuntimeOptions)

    @model_validator(mode="after")
    def validate_resources(self):
        if len(set(self.volumes)) != len(self.volumes) or any(
            not path.startswith("/") or posixpath.normpath(path) != path or path == "/" or ":" in path or "\0" in path
            for path in self.volumes
        ):
            raise ValueError("数据目录必须是互不重复的容器绝对路径")
        keys = [field.key for field in self.environment_fields]
        if len(keys) != len(set(keys)):
            raise ValueError("环境变量表单名称不能重复")
        if any(not item.strip() or len(item) > 160 for item in self.capabilities):
            raise ValueError("能力标签无效")
        _options, mounts = app_mounts.migrate_legacy_options(
            self.runtime_options.model_dump(), [item.model_dump() for item in self.mounts],
        )
        try:
            app_mounts.validate_mounts(mounts, occupied=self.volumes)
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from exc
        return self


class AppTemplateUpdateRequest(AppTemplateRequest):
    revision: str = Field(..., min_length=64, max_length=64)


class ComposeTemplateRequest(BaseModel):
    key: str = Field(..., min_length=2, max_length=80, pattern="^[a-z0-9][a-z0-9-]*$")
    name: str = Field(..., min_length=1, max_length=160)
    category: str = Field(default="自定义", min_length=1, max_length=80)
    description: str = Field(..., min_length=1, max_length=1000)
    version: str = Field(default="1", min_length=1, max_length=80)
    risk_level: Literal["low", "medium", "high"] = "medium"
    capabilities: list[str] = Field(default_factory=list, max_length=50)
    environment_fields: list[AppEnvironmentField] = Field(default_factory=list, max_length=100)
    compose_content: str = Field(..., min_length=1, max_length=1024 * 1024)

    @model_validator(mode="after")
    def validate_template(self):
        if any(not value.strip() for value in (self.name, self.category, self.description, self.version, self.compose_content)):
            raise ValueError("模板信息不能为空")
        if len(self.compose_content.encode("utf-8")) > 1024 * 1024 or "\0" in self.compose_content:
            raise ValueError("Compose 内容无效或超过 1 MB")
        keys = [field.key for field in self.environment_fields]
        if len(keys) != len(set(keys)) or any(not field.label.strip() for field in self.environment_fields):
            raise ValueError("环境变量名称不能重复，显示名称不能为空")
        if any(not value.strip() or len(value) > 160 for value in self.capabilities):
            raise ValueError("功能标签无效")
        return self


class ComposeTemplateUpdateRequest(ComposeTemplateRequest):
    revision: str = Field(..., min_length=64, max_length=64)


class AppSourceRequest(BaseModel):
    manifest: str = Field(..., min_length=1, max_length=2 * 1024 * 1024)


class AppSourceSaveRequest(AppSourceRequest):
    revision: str = Field(..., min_length=64, max_length=64)


class VolumeSelection(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    fingerprint: str = Field(..., min_length=64, max_length=64)


class BindSelection(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    fingerprint: str = Field(..., min_length=64, max_length=64)


class BackupResourceSelection(BaseModel):
    kind: Literal["volume", "bind"]
    identifier: str = Field(..., min_length=1, max_length=4096)
    fingerprint: str = Field(..., min_length=64, max_length=64)


class AppBackupRequest(BaseModel):
    container_id: str = Field(..., min_length=1, max_length=128)
    resources: list[BackupResourceSelection] = Field(..., min_length=1, max_length=100)


class UninstallAppRequest(BaseModel):
    delete_data: bool = False
    container_id: str | None = Field(default=None, max_length=128)
    volumes: list[VolumeSelection] = Field(default_factory=list, max_length=100)
    binds: list[BindSelection] = Field(default_factory=list, max_length=100)


class UpdateAppRequest(BaseModel):
    version: str | None = Field(default=None, min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}$")
    registry_config_dir: str | None = Field(default=None, max_length=4096)


class AppPortMapping(BaseModel):
    container_port: int = Field(..., ge=1, le=65535)
    protocol: Literal["tcp", "udp"]
    host_ip: str = Field(default="", max_length=45)
    host_port: int = Field(..., ge=1, le=65535)


class AppMountMapping(BaseModel):
    type: Literal["bind", "volume"]
    source: str = Field(..., min_length=1, max_length=4096)
    destination: str = Field(..., min_length=1, max_length=4096)
    read_only: bool = False


class AppRestartPolicy(BaseModel):
    name: Literal["no", "always", "unless-stopped", "on-failure"]
    maximum_retry_count: int = Field(default=0, ge=0, le=10000)


class AppAdvancedChanges(BaseModel):
    command: list[str] | None = Field(default=None, max_length=100)
    restart_policy: AppRestartPolicy | None = None
    memory_bytes: int | None = Field(default=None, ge=0, le=2**63 - 1)
    nano_cpus: int | None = Field(default=None, ge=0, le=2**63 - 1)
    add_ports: list[AppPortMapping] = Field(default_factory=list, max_length=100)
    remove_ports: list[AppPortMapping] = Field(default_factory=list, max_length=100)
    add_mounts: list[AppMountMapping] = Field(default_factory=list, max_length=100)
    remove_mounts: list[str] = Field(default_factory=list, max_length=100)


class AppConfigurationRequest(BaseModel):
    revision: str = Field(..., min_length=64, max_length=64)
    name: str = Field(..., min_length=1, max_length=160)
    host_port: int | None = Field(default=None, ge=1024, le=65535)
    host_pid: bool
    docker_socket: bool | None = None
    host_mnt: bool | None = None
    network_mode: Literal["bridge", "host"] | None = None
    environment_updates: dict[str, str] = Field(default_factory=dict)
    environment_remove: list[str] = Field(default_factory=list)
    advanced: AppAdvancedChanges | None = None


class AssociateComposeRequest(BaseModel):
    target_scope: TargetScope
    project: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=160)


class AssociateContainerRequest(BaseModel):
    target_scope: TargetScope
    container_id: str = Field(..., min_length=12, max_length=128)
    name: str = Field(..., min_length=1, max_length=160)


class AssociateServiceRequest(BaseModel):
    target_scope: TargetScope
    unit: str = Field(..., min_length=1, max_length=160)
    name: str = Field(..., min_length=1, max_length=160)


class ComposeContextRequest(BaseModel):
    working_dir: str = Field(..., min_length=1, max_length=4096)
    files: list[str] = Field(..., min_length=1, max_length=20)
    env_files: list[str] = Field(default_factory=list, max_length=20)
    profiles: list[str] = Field(default_factory=list, max_length=20)
    registry_config_dir: str = Field(default="", max_length=4096)


class ComposeInstallPreviewRequest(BaseModel):
    target_scope: TargetScope
    context: ComposeContextRequest


class ComposeInstallRequest(ComposeInstallPreviewRequest):
    name: str = Field(..., min_length=1, max_length=160)
    project: str = Field(..., min_length=1, max_length=120)
    revision: str = Field(..., min_length=64, max_length=64)
    runtime_revision: str = Field(..., min_length=64, max_length=64)


class ComposeTemplatePreviewRequest(BaseModel):
    target_scope: TargetScope
    app_key: str = Field(..., min_length=1, max_length=80)
    template_revision: str = Field(..., min_length=64, max_length=64)
    environment: dict[str, str] = Field(default_factory=dict, max_length=100)
    profiles: list[str] = Field(default_factory=list, max_length=20)


class ComposeTemplateInstallRequest(ComposeTemplatePreviewRequest):
    name: str = Field(..., min_length=1, max_length=160)
    project: str = Field(..., min_length=1, max_length=100)
    revision: str = Field(..., min_length=64, max_length=64)
    runtime_revision: str = Field(..., min_length=64, max_length=64)


class ComposeTakeoverRequest(BaseModel):
    context: ComposeContextRequest
    revision: str = Field(..., min_length=64, max_length=64)
    runtime_revision: str = Field(..., min_length=64, max_length=64)


class ComposeContextChangeRequest(BaseModel):
    context: ComposeContextRequest
    base_revision: str = Field(..., min_length=64, max_length=64)
    runtime_revision: str = Field(..., min_length=64, max_length=64)


class ComposeContextSaveRequest(ComposeContextChangeRequest):
    revision: str = Field(..., min_length=64, max_length=64)


class ComposeEnvironmentChangeRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    revision: str = Field(..., min_length=64, max_length=64)
    base_revision: str = Field(..., min_length=64, max_length=64)
    runtime_revision: str = Field(..., min_length=64, max_length=64)
    variable_updates: dict[str, str] = Field(default_factory=dict)
    variable_remove: list[str] = Field(default_factory=list, max_length=100)


class ComposeRevisionRequest(BaseModel):
    revision: str = Field(..., min_length=64, max_length=64)


class SystemServiceActionRequest(ComposeRevisionRequest):
    action: Literal["start", "stop", "restart"]


class ComposeInstanceActionRequest(ComposeRevisionRequest):
    action: Literal["up", "stop", "restart", "pull", "pull_up"]
    runtime_revision: str = Field(..., min_length=64, max_length=64)


class ComposeInstanceUninstallRequest(ComposeRevisionRequest):
    runtime_revision: str = Field(..., min_length=64, max_length=64)
    volumes: list[VolumeSelection] = Field(default_factory=list, max_length=100)
    binds: list[BindSelection] = Field(default_factory=list, max_length=100)


__all__ = [
    "AppAdvancedChanges",
    "AppBackupRequest",
    "AppConfigurationRequest",
    "AppEnvironmentField",
    "AppMountMapping",
    "AppPortMapping",
    "AppRestartPolicy",
    "AppRuntimeOptions",
    "AppSourceRequest",
    "AppSourceSaveRequest",
    "AppTemplateMount",
    "AppTemplateRequest",
    "AppTemplateUpdateRequest",
    "AssociateComposeRequest",
    "AssociateContainerRequest",
    "AssociateServiceRequest",
    "BackupResourceSelection",
    "BindSelection",
    "ComposeContextChangeRequest",
    "ComposeContextRequest",
    "ComposeContextSaveRequest",
    "ComposeEnvironmentChangeRequest",
    "ComposeInstallPreviewRequest",
    "ComposeInstallRequest",
    "ComposeInstanceActionRequest",
    "ComposeInstanceUninstallRequest",
    "ComposeRevisionRequest",
    "ComposeTakeoverRequest",
    "ComposeTemplateInstallRequest",
    "ComposeTemplatePreviewRequest",
    "ComposeTemplateRequest",
    "ComposeTemplateUpdateRequest",
    "InstallAppRequest",
    "SystemServiceActionRequest",
    "UninstallAppRequest",
    "UpdateAppRequest",
    "VolumeSelection",
]
