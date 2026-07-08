# 栈枢 StackPilot 功能设计文档

## 1. 产品定位

栈枢 StackPilot 是一个面向个人、小团队和自托管环境的多 Linux 服务器运维中枢。它不再以“本机 Docker 面板”或“VPS 梯子维护工具”为核心，而是以统一管理多个 Linux 目标为产品主线。

StackPilot 需要覆盖：

- 本机服务器。
- 家用服务器。
- 轻量 VPS。
- NAS、软路由等 Linux 目标。
- 私有化部署环境。
- 安装 Docker 的服务器和未安装 Docker 的轻量服务器。

核心目标不是再做一个传统控制台，而是做一个具备智能运维能力的服务器中枢：用户可以在页面中选择目标服务器、执行常规运维，也可以通过对话让系统自动分析、规划、执行和验证运维任务。

Docker 是服务器能力之一，不是 StackPilot 管理服务器的前提。未安装 Docker、内存不足或只适合 SSH 运维的 VPS，仍然应该可以完成连接检查、资源检查、命令执行、文件上传、systemd 服务管理、日志查看、网络服务巡检和批量任务。

VPS 搭梯子、Sing-Box、Nginx、证书、订阅和隧道维护属于“网络服务”场景，应作为服务器详情中的一个能力域或插件能力存在，不应继续绑架 StackPilot 的主产品定位。

## 2. 技术约束

- 前端：Vue 3。
- 后端：Python。
- 默认数据库：SQLite。
- 可选数据库：PostgreSQL。
- 主要管理目标：Linux 服务器。
- 远程连接方式：StackPilot 保存加密 SSH 私钥，由服务端发起连接。
- 目标规模：个人使用通常 10 台以内，但产品设计应支持大批量服务器管理。
- Docker / Docker Compose 只对具备 Docker 能力的目标开放。
- 部署 StackPilot 的服务器是系统宿主目标，不进入 VPS / Sing-Box-Plus 资产清单；它只在全局目标选择中提供本机 Docker、文件、监控和 systemd 能力，已有远程 VPS 资产不能替代这台宿主目标。
- 前端开发必须按页面、路由和主视图拆分文件，不把多个主页面堆进一个组件。

## 3. 设计原则

### 3.1 目标先行

所有运维功能必须先明确目标范围：

- 单台服务器。
- 服务器分组。
- 标签筛选结果。
- 手动多选服务器。
- 全部在线服务器。

全局目标选择器是核心交互。Docker、文件、终端、监控、备份、对话运维和批量任务都应读取同一套目标上下文。页面内可以临时覆盖目标，但当前目标必须始终可见。

### 3.2 能力感知

每台服务器不默认支持全部功能。系统应通过探测结果为服务器挂载能力标签：

- `ssh`：SSH 可连接。
- `sudo`：可执行提权命令。
- `systemd`：可查看和管理 systemd 服务。
- `files`：可上传、下载、编辑和管理文件。
- `metrics`：可采集 CPU、内存、磁盘、负载和进程信息。
- `docker`：可管理 Docker 和 Compose。
- `network_service`：可管理 Sing-Box、Nginx、证书、订阅和隧道。

当目标不具备某项能力时，页面应显示当前目标不支持该操作，并提供可执行的下一步，例如切换目标、重新探测或查看连接状态。除非用户明确要求，不应生成安装 Docker 或安装依赖的兜底流程。

### 3.3 页面职责单一

每个页面只承担一个主任务，避免把服务器、Docker、监控、文件、任务、应用市场、对话运维混在同一个页面里。

页面结构统一采用：

- 顶部目标选择和主操作。
- 少量关键指标。
- 一个主体区域。
- 详情、执行日志和高风险确认进入独立页面、抽屉或任务详情。

### 3.4 批量操作可审计

类似 JumpServer 的批量操作必须具备完整执行链路：

1. 选择目标范围。
2. 选择操作。
3. 预检目标能力和风险。
4. 展示影响服务器、命令、文件路径或服务名。
5. 用户确认高风险操作。
6. 按并发限制执行。
7. 每台服务器独立记录输出、错误、耗时和最终状态。
8. 支持只重试失败目标。

批量执行不是简单循环命令，而是可追踪、可取消、可复验的运维任务。

### 3.5 智能运维优先

传统面板要求用户知道命令、路径、容器、日志和配置关系。StackPilot 的重点是让用户用自然语言表达目标，例如：

- “检查所有生产服务器的磁盘压力。”
- “帮我看看东京 VPS 为什么连接不上。”
- “批量查看 nginx 服务状态。”
- “上传这个配置文件到选中的服务器。”
- “检查 Docker 里哪个容器占用空间最多。”
- “重启这三台服务器上的 sing-box 服务。”

系统应能自动完成：

- 目标解析。
- 能力探测。
- 环境探测。
- 风险识别。
- 执行计划生成。
- 命令或 API 调用。
- 结果验证。
- 失败后的修复建议。
- 必要时请求用户确认。

### 3.6 高风险操作必须可控

AI 可以主动执行低风险读取、分析和检查类操作。涉及删除、覆盖、重启关键服务、修改防火墙、修改系统用户、清空数据卷、恢复备份等操作时，必须进入确认流程。

批量高风险操作必须先展示：

- 影响服务器列表。
- 实际命令或操作类型。
- 目标路径、服务名、容器名或资源名。
- 风险等级。
- 可取消的目标。

### 3.7 插件化扩展

核心功能聚焦通用 Linux 服务器管理。订阅管理、网络代理管理、特定应用源、备份目标、监控扩展等应作为插件或能力域存在。

插件必须声明：

- 可访问的数据。
- 可执行的操作。
- 风险等级。
- 是否允许 AI 调用。
- 是否需要用户确认。

## 4. 核心模块

### 4.1 总览

总览用于查看当前目标范围内的服务器整体状态。它可以展示单台服务器，也可以展示分组或多选目标的聚合状态。

主要能力：

- 服务器数量、在线数量和异常数量。
- CPU、内存、磁盘和负载摘要。
- SSH、systemd、Docker、文件和网络服务能力分布。
- 最近告警。
- 最近批量任务。
- 最近 AI 运维任务。

页面边界：

- 只展示状态和入口。
- 不承载 Docker 具体操作。
- 不承载文件管理。
- 不承载完整任务日志。

参考图：

![服务器列表](design-images/00-server-list-reference.png)

### 4.2 服务器资产

服务器资产是多服务器管理的基础页面，替代单一的 VPS 管理入口。

主要能力：

- 添加 Linux 服务器。
- 自动维护 StackPilot 宿主目标，并将其排除在 VPS / Sing-Box-Plus 清单之外。
- 保存加密 SSH 私钥。
- 管理主机名、端口、用户、供应商、区域、环境和标签。
- 分组管理。
- 连接探测。
- 指纹校验。
- 能力探测。
- 最近检查结果。
- 服务器详情。

服务器详情建议拆分为：

- 概况。
- 连接。
- 资源。
- 服务。
- 文件。
- 终端。
- 网络服务。
- 任务。

“网络服务”标签页承载原 VPS 管理中与 Sing-Box、Nginx、证书、订阅、隧道相关的能力。

### 4.3 全局目标选择器

全局目标选择器是 StackPilot 的核心基础设施。

目标模式：

- `server:<id>`：单台服务器。
- `group:<id>`：服务器分组。
- `tags:<expr>`：标签筛选。
- `manual:<ids>`：手动多选。
- `all-online`：全部在线服务器。

前端应将目标状态存入全局 store，并同步到 URL query。后端 API 必须接收 `target_scope`，统一解析目标后再进入业务服务。

所有页面都应显示当前目标：

- 单目标页面直接执行。
- 多目标页面进入批量任务或聚合视图。
- 目标不支持当前能力时显示能力缺失状态。

### 4.4 批量任务

批量任务用于处理多服务器操作，参考 JumpServer 的批量执行体验，但第一阶段不追求完整堡垒机能力。

第一阶段支持：

- 批量连通性检查。
- 批量资源检查。
- 批量执行命令。
- 批量上传文件。
- 批量查看 systemd 服务状态。
- 批量重启 systemd 服务。

核心流程：

1. 选择目标范围。
2. 选择操作。
3. 配置参数。
4. 预检能力、权限和风险。
5. 高风险操作确认。
6. 并发执行。
7. 结果矩阵。
8. 失败重试。

结果矩阵应展示：

- 服务器。
- 状态。
- 耗时。
- 输出摘要。
- 错误摘要。
- 操作入口。

### 4.5 终端

终端分为单服务器交互终端和多服务器广播终端。

单服务器终端：

- 目标来自全局目标选择器。
- 支持工作目录。
- 显示连接用户、Shell、PID 和当前路径。
- 会话断开后记录退出状态。

多服务器广播终端：

- 左侧显示目标服务器列表和连接状态。
- 右侧输入命令。
- 命令广播到选中的服务器。
- 每台服务器独立输出窗格。
- 支持失败优先、按服务器筛选和关键字搜索。
- 支持断开某台、重连失败目标。

高风险命令必须确认，例如：

- `rm`、`mv` 覆盖、`chmod -R`、`chown -R`。
- `reboot`、`shutdown`。
- `systemctl restart`、`systemctl stop`。
- `iptables`、`ufw`、`firewall-cmd`。
- 重定向覆盖系统文件。

### 4.6 Docker 管理

Docker 管理只对具备 `docker` 能力的目标开放。

主要能力：

- 容器列表、启动、停止、重启、删除。
- 容器日志查看。
- 容器资源占用。
- 镜像列表、拉取、删除。
- 数据卷列表、挂载关系、占用空间。
- 网络列表、容器连接关系。
- Compose 项目识别、启动、停止、更新。
- 容器终端。

目标规则：

- 单台 Docker 目标：展示完整 Docker 管理页面。
- 多台 Docker 目标：展示聚合摘要，危险操作进入批量任务。
- 目标无 Docker 能力：展示能力缺失状态，不提供自动安装兜底。

智能运维能力：

- 分析容器启动失败原因。
- 根据日志判断常见错误。
- 检查端口冲突。
- 检查数据卷权限。
- 识别异常资源占用。
- 生成安全的 Compose 修改建议。

页面建议：

- Docker 概览。
- 容器列表。
- 容器详情。
- 镜像管理。
- 数据卷管理。
- Compose 项目。

### 4.7 应用市场

应用市场用于安装、更新和管理常见自托管应用。应用市场依赖目标服务器具备 Docker 或目标模板声明的运行能力。

主要能力：

- 应用分类。
- 应用搜索。
- 选择目标服务器。
- 安装向导。
- 配置模板。
- 依赖检查。
- 端口冲突检查。
- 数据目录选择。
- 安装后健康检查。
- 更新和卸载。

目标规则：

- 安装前必须选择单台目标服务器。
- 如果目标无 Docker 能力，Docker 模板不可安装。
- 不同服务器上的应用实例必须通过 `server_id` 区分。

应用来源：

- 内置官方应用清单。
- 用户自定义应用模板。
- 后续支持社区应用源。

### 4.8 服务器监控

监控用于轻量观察服务器运行状态，不做复杂 APM。

主要能力：

- CPU 负载。
- 内存使用。
- 磁盘使用。
- 网络速率。
- 进程资源排行。
- Docker 容器资源排行。
- 温度、电源、硬盘健康信息。
- systemd 服务状态。
- 告警列表。

目标规则：

- 单台目标展示详细指标。
- 多台目标展示聚合指标和异常排序。
- Docker 指标只对具备 Docker 能力的服务器展示。

参考图：

![监控](design-images/04-monitoring.png)

### 4.9 文件管理

文件管理用于浏览、上传、下载、编辑和管理目标服务器文件。

主要能力：

- 目录浏览。
- 文件上传、下载、重命名、移动、复制、删除。
- 文本文件编辑。
- 权限查看和修改。
- 文件搜索。
- 压缩和解压。
- 大文件识别。
- 常用目录收藏。

目标规则：

- 单台本机目标走宿主文件系统；单台远程 Linux 目标走已确认主机指纹的 SSH/SFTP。
- 多台目标默认进入批量上传或批量命令流程。
- 修改文件前应创建可追踪备份或提示用户确认。

高风险边界：

- 删除目录。
- 覆盖文件。
- 修改系统关键目录。
- 批量权限修改。

### 4.10 智能运维对话

智能运维对话是 StackPilot 的核心差异点。它必须理解当前全局目标，也允许用户在对话中指定目标范围。

核心流程：

1. 理解用户目标。
2. 解析目标范围。
3. 探测服务器能力和状态。
4. 生成执行计划。
5. 标注风险等级。
6. 自动执行低风险步骤。
7. 高风险步骤请求确认。
8. 执行后验证结果。
9. 输出操作报告和后续建议。

工具能力：

- 读取系统信息。
- 读取 Docker 状态。
- 读取日志。
- 执行受控命令。
- 修改 Compose 文件。
- 操作文件。
- 触发备份。
- 启停容器。
- 查询应用市场模板。
- 查询历史任务和告警。

任务记录：

- 每次对话触发的运维操作都生成任务。
- 多目标操作生成批量任务。
- 任务保留计划、执行步骤、命令摘要、输出摘要、风险确认、结果验证。
- 用户可以从任务详情继续追问。

参考图：

![运行任务](design-images/02-job-list.png)

![任务详情](design-images/03-job-detail.png)

### 4.11 任务中心

任务中心用于查看所有后台任务、批量任务和 AI 运维任务。

任务类型：

- 连接探测。
- 资源检查。
- 批量命令。
- 文件上传。
- systemd 服务操作。
- 应用安装。
- 应用更新。
- Docker 操作。
- 文件操作。
- 备份。
- 恢复。
- 健康检查。
- AI 运维。
- 插件任务。

任务状态：

- 排队中。
- 执行中。
- 等待确认。
- 部分成功。
- 成功。
- 失败。
- 已取消。

页面边界：

- 任务列表只看状态和入口。
- 任务详情展示目标服务器、步骤、日志摘要、确认项和结果矩阵。

### 4.12 备份与恢复

备份与恢复用于保护应用配置、Compose 文件、数据目录和关键系统配置。

主要能力：

- 手动备份。
- 定时备份。
- 应用级备份。
- 文件级备份。
- Docker Compose 备份。
- 数据卷备份。
- 备份下载。
- 备份恢复。
- 恢复前差异预览。

目标规则：

- 备份必须绑定 `server_id`。
- 恢复必须确认目标服务器。
- 多目标备份进入批量任务。

参考图：

![备份](design-images/06-backups.png)

### 4.13 应用和系统日志

日志中心用于集中查看系统日志、Docker 日志和应用日志。

主要能力：

- systemd 日志。
- Docker 容器日志。
- Nginx / Caddy 日志。
- 应用日志路径识别。
- 关键词过滤。
- 时间范围过滤。
- 错误聚合。

智能运维能力：

- 自动总结错误原因。
- 标记关键日志片段。
- 关联到服务器、容器、端口、文件和任务。
- 给出下一步检查建议。

### 4.14 插件中心

插件中心用于扩展非核心能力。

插件类型：

- 应用源插件。
- 监控插件。
- 备份目标插件。
- 网络工具插件。
- 订阅管理插件。
- 自定义运维 Skill。

参考图：

![Skill](design-images/07-skills.png)

### 4.15 订阅管理插件

订阅管理不是 StackPilot 核心能力，只作为插件或网络服务能力提供。

主要能力：

- 订阅列表。
- 节点数量检查。
- 可用性检查。
- 证书到期提醒。
- 域名命中检查。
- 定时检查。

页面边界：

- 不进入首页重点区域。
- 不影响产品对外定位。
- 不与 Docker、文件、监控页面混合。

参考图：

![订阅](design-images/05-subscriptions.png)

## 5. 信息架构

建议主导航：

- 总览
- 服务器
- Docker
- 文件
- 终端
- 批量任务
- 监控
- 应用市场
- 任务
- 对话运维
- 备份
- 日志
- 插件
- 设置

服务器详情二级入口：

- 概况
- 连接
- 资源
- 服务
- 文件
- 终端
- 网络服务
- 任务

插件安装后可追加二级入口，例如：

- 插件 / 订阅管理
- 插件 / 自定义 Skill

## 6. 数据模型草案

### 6.1 Server

- id
- name
- host
- port
- ssh_user
- provider
- region
- environment
- status
- os
- arch
- kernel
- hostname
- tags
- notes
- last_checked_at
- created_at
- updated_at

### 6.2 ServerCredential

- id
- server_id
- auth_type
- username
- encrypted_private_key
- passphrase_secret_ref
- fingerprint
- status
- created_at
- updated_at

私钥必须加密存储。订阅 token、root 密码、私钥原文和临时密钥文件不能提交到仓库。

### 6.3 ServerCapability

- id
- server_id
- key
- status
- version
- detail
- last_checked_at
- created_at
- updated_at

能力 key 包括：

- ssh
- sudo
- systemd
- files
- metrics
- docker
- network_service

### 6.4 ServerGroup

- id
- name
- description
- tags
- created_at
- updated_at

### 6.5 ServerGroupMember

- id
- group_id
- server_id
- created_at

### 6.6 ServerServiceState

- id
- server_id
- service_name
- status
- enabled
- pid
- memory
- last_checked_at
- raw

### 6.7 ServerNetworkProfile

- id
- server_id
- sing_box_status
- sing_box_version
- nginx_status
- nginx_version
- certificate_days
- public_endpoint
- subscription_url
- subscription_domain
- subscription_scheme
- expected_node_host
- sni
- rathole_endpoint
- tunnel_mode
- detected_config
- updated_at

该模型承载原 VPS 管理中的网络服务字段，避免污染通用 `Server`。

### 6.8 DockerContainer

- id
- server_id
- docker_id
- name
- image
- status
- ports
- mounts
- compose_project
- created_at
- updated_at

### 6.9 AppInstance

- id
- server_id
- app_key
- name
- version
- compose_project
- install_path
- status
- config
- created_at
- updated_at

### 6.10 OpsTask

- id
- server_id
- batch_id
- source
- title
- status
- risk_level
- plan
- steps
- confirmations
- result
- created_at
- updated_at

### 6.11 OpsBatch

- id
- title
- target_scope
- operation_type
- status
- risk_level
- plan
- confirmation
- concurrency
- created_by
- created_at
- updated_at

### 6.12 OpsBatchTarget

- id
- batch_id
- server_id
- status
- started_at
- finished_at
- duration_ms
- stdout_summary
- stderr_summary
- exit_code
- result

### 6.13 TerminalSession

- id
- mode
- target_scope
- status
- created_by
- started_at
- ended_at

### 6.14 Backup

- id
- server_id
- target_type
- target_id
- name
- path
- size
- status
- created_at

### 6.15 Plugin

- id
- key
- name
- version
- status
- permissions
- ai_callable
- created_at
- updated_at

## 7. 后端架构

建议后端拆分为以下服务：

- API Service：HTTP API 和鉴权。
- Target Service：目标范围解析、能力判断和权限检查。
- Credential Service：SSH 私钥加密、指纹和凭据状态。
- Runner Service：统一执行层。
- Agent Service：智能运维编排。
- Task Service：任务队列、状态、日志和确认。
- Batch Service：批量任务编排、并发控制、失败重试。
- Docker Service：Docker API 封装。
- File Service：文件操作。
- Monitor Service：系统监控采集。
- Systemd Service：系统服务状态和操作。
- Terminal Service：单目标和多目标终端会话。
- App Market Service：应用模板和安装。
- Backup Service：备份与恢复。
- Plugin Service：插件注册、权限和运行。
- Settings Service：系统设置。

### 7.1 Runner Service

所有跨目标操作必须通过统一执行层。

Runner 类型：

- `LocalRunner`：管理 StackPilot 本机。
- `SshRunner`：管理远程 Linux。
- `DockerRunner`：管理具备 Docker 能力的目标。

业务模块不应各自处理 SSH 连接。Docker、文件、监控、终端、systemd、批量任务和对话运维都应先解析目标，再使用 Runner 执行。

### 7.2 API 目标参数

所有受目标影响的 API 应接收目标参数：

- 单目标：`server_id`。
- 多目标：`target_scope`。

示例：

```json
{
  "target_scope": {
    "type": "manual",
    "server_ids": [1, 3, 7]
  }
}
```

## 8. 前端架构

前端使用 Vue 3。页面按主导航拆分，不把多个页面堆进同一个组件。

建议目录：

```text
src/
  pages/
    dashboard/
    servers/
    docker/
    files/
    terminal/
    batch/
    marketplace/
    monitoring/
    tasks/
    chatops/
    backups/
    logs/
    plugins/
    settings/
  components/
    layout/
    target/
    servers/
    metrics/
    tables/
    dialogs/
    task/
    docker/
    files/
    terminal/
  composables/
    useTargetScope.ts
    useServerCapabilities.ts
  stores/
    target.ts
    notifications.ts
    auth.ts
  services/
  types/
```

关键共享组件：

- `TargetSelector`：全局目标选择器。
- `TargetCapabilityGate`：能力缺失状态。
- `ServerPicker`：服务器、分组、标签和手动多选。
- `BatchExecutionMatrix`：批量结果矩阵。
- `RiskConfirmDialog`：高风险确认。
- `TerminalBroadcastPanel`：多服务器广播终端。

## 9. 智能运维执行边界

### 9.1 自动执行

可自动执行：

- 连接状态读取。
- 资源状态读取。
- systemd 服务状态读取。
- 日志读取。
- 磁盘占用分析。
- Docker 列表读取。
- 配置文件读取。
- 健康检查。
- 低风险诊断命令。

### 9.2 需要确认

必须确认：

- 删除文件或目录。
- 覆盖文件。
- 停止或重启服务。
- 重启服务器。
- 删除容器、镜像、数据卷。
- 修改配置文件。
- 修改防火墙。
- 恢复备份。
- 卸载应用。
- 修改系统用户和权限。
- 批量执行会改变系统状态的命令。

### 9.3 禁止默认执行

默认禁止：

- 清空磁盘。
- 批量删除未知目录。
- 修改 SSH 登录策略。
- 覆盖用户手写 Compose 文件且无备份。
- 执行插件未声明权限的操作。
- 在未确认目标范围时执行批量变更。
- 为能力缺失目标自动安装 Docker 或系统依赖。

## 10. 首批功能优先级

第一阶段应先建立多目标基础设施，再逐步迁移现有页面。

1. 通用服务器资产模型。
2. 加密 SSH 私钥保存和指纹校验。
3. 连接探测、资源探测、systemd 探测和能力标签。
4. 全局目标选择器。
5. 单服务器系统终端迁移到目标执行层。
6. 批量任务：连通性检查、资源检查、执行命令、上传文件、查看 systemd 服务、重启 systemd 服务。
7. 多服务器广播终端。
8. 文件管理迁移到目标执行层。
9. 监控迁移到目标执行层。
10. Docker 页面增加能力感知和目标选择。
11. 应用市场按目标服务器安装和管理实例。
12. 原 VPS 管理降级到服务器详情的网络服务能力域。
13. 对话运维接入目标范围和批量任务。
14. 任务中心补齐批量任务和目标结果矩阵。

## 11. 对现有实现的纠偏要求

现有实现中，部分能力默认面向本机或固定 `server_id=1`。后续开发必须逐步消除这些隐含默认：

- Docker、应用市场、备份、监控、文件和终端必须显式绑定目标服务器。
- 原 VPS 页面中的 Sing-Box、Nginx、证书和订阅字段应迁移到网络服务能力域。
- 无 Docker 目标不得显示可执行的 Docker 变更操作。
- 多目标操作不得复用单目标 API 临时循环，应进入批量任务模型。
- 所有高风险批量操作必须先展示影响服务器、命令和风险，再由用户确认。

## 12. 设计图归档

当前归档的设计图只覆盖一部分功能，不代表完整产品范围：

- `docs/design-images/00-server-list-reference.png`
- `docs/design-images/01-install-wizard.png`
- `docs/design-images/02-job-list.png`
- `docs/design-images/03-job-detail.png`
- `docs/design-images/04-monitoring.png`
- `docs/design-images/05-subscriptions.png`
- `docs/design-images/06-backups.png`
- `docs/design-images/07-skills.png`

后续仍需要补充：

- 全局目标选择器。
- 服务器资产。
- 服务器详情。
- 批量任务。
- 多服务器广播终端。
- Docker 管理。
- 应用市场。
- 文件管理。
- 对话运维。
- 日志中心。
- 设置。
