# aTrust 回环防护

`stackpilot-atrust-bypass.service` 按镜像名称中的 `atrust` 自动识别
运行中的容器，监控它们的 Docker `bridge` 网络，避免容器自身发往
`10.0.0.0/8` 的 TCP 和 UDP 流量被 Mihomo 捕获后再次送回 aTrust
SOCKS5 入口。镜像的仓库名称会参与匹配，注册表、命名空间和标签不参与匹配。

服务根据容器当前的 IP 和 MAC 地址维护独立的 nftables 规则和一条
策略路由。容器网络变化时会重新生成规则；其他容器和局域网设备的
代理路径不受该规则影响。容器内通过 aTrust 隧道转发的流量仍由
容器自己的路由处理。容器停止、删除或断开 Docker 网络时会移除其
匹配规则，重新启动或连接后会按当前网络地址恢复。系统启动时，
服务会先建立规则，再启动 Mihomo。Docker 启用了 live-restore，
Docker 服务停止时容器仍可能运行，因此防护服务停止时会保留现有
规则；Docker 再次启动时会自动恢复防护服务并重新核对规则。

在本机检查状态：

```sh
systemctl status stackpilot-atrust-bypass.service
ip -4 rule show
sudo nft list table inet stackpilot_atrust_bypass
docker ps --format '{{.Names}}\t{{.Image}}'
```

该服务不管理 Keepalived 的主备优先级，也不会验证 aTrust 登录状态。
