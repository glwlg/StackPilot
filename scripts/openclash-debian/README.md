# Debian OpenClash integration

This integration runs the pinned OpenClash and LuCI sources in an isolated
Debian runtime. StackPilot embeds LuCI through a separate authenticated
origin. Mihomo remains a host service and receives validated configurations
through the local control service.

`build-runtime.sh` builds the pinned upstream components under
`/opt/stackpilot-openclash/runtime`. It refuses to overwrite an existing
runtime. `install.sh` imports an OpenWrt configuration and creates the private
state, service account, credentials and systemd units. Its five arguments are
the import directory, the OpenWrt address, the old and new node names for the
SSH rule, and the proxy group used to update subscriptions. Installation
does not activate the subscription timer or replace the running Mihomo
configuration; validate the imported configuration before making that change.

On this host, the persistent OpenClash state is in
`/var/lib/stackpilot-openclash`. Configuration generation uses an isolated copy
of that state; the candidate is validated with Mihomo before the control
service applies it. DNS, TUN, the local SOCKS and SSH rules, and the US-LB
proxy are managed by the Debian overlay. Existing Mihomo proxy selections are
retained when their corresponding nodes still exist.

The plugin settings page manages the proxy and DNS modes, TUN stack and
excluded networks, QUIC GSO, the controller, IPv6, Mihomo's GEO update
interval, streaming unlock selection and scheduled Mihomo restarts. The
settings are initialized from the active Mihomo configuration, so installing
the page does not change the current TUN or GEO behavior. Saving applies a
validated candidate; failures restore the previous settings. Changing the
controller port, secret or QUIC GSO setting requires a Mihomo restart.

Streaming detection runs the pinned OpenClash detector as the unprivileged
runtime account. It can switch configured policy groups and make network
requests; it runs only when enabled. The Debian timer also performs the
configured scheduled restart and retains the selected nodes after the restart.
GEO updates use Mihomo's built-in interval rather than OpenWrt's independent
per-file cron jobs.

The subscription updater uses an authenticated listener at
`127.0.0.1:32183` and the configured Mihomo proxy group. Its schedule follows
the OpenClash subscription settings. The old `sync-openclash.timer` and the
new `stackpilot-openclash-schedule.timer` must not be enabled at the same
time, because both would manage the Mihomo configuration.

Service health can be inspected with:

```sh
systemctl status stackpilot.service mihomo.service \
  stackpilot-openclash-control.service stackpilot-openclash-ui.service \
  stackpilot-openclash-gateway.service stackpilot-openclash-schedule.timer
```

LuCI listens on `127.0.0.1:32182`; the browser gateway listens on port
`32181`. On this host, Zoraxy terminates TLS for
`https://openclash.example.com` and forwards requests to the gateway.
StackPilot reads that address from `STACKPILOT_OPENCLASH_HTTPS_GATEWAY_ORIGIN`.
The gateway trusts forwarded headers only from the addresses in
`STACKPILOT_OPENCLASH_TRUSTED_PROXIES`. Its browser origin must remain
separate from StackPilot's origin.

OpenWrt firewall and route management, OpenWrt package management, and
OpenClash's core updater are not provided by this port. OpenWrt dnsmasq
redirection, firewall access lists, regional bypass ipsets, and their
associated update jobs are also not available; TUN excluded networks are
managed in the Debian plugin settings instead.
