local SYS = require "luci.sys"
local UTIL = require "luci.util"
local datatype = require "luci.cbi.datatypes"
local uci = require "luci.model.uci".cursor()
local stored_options = assert(uci:get_all("openclash", "config"), "无法读取 OpenClash 设置")

local function current(key, default)
	local value = stored_options[key]
	if value == nil then return default end
	return value
end

local route_list = current("debian_route_exclude", {})
if type(route_list) == "string" then route_list = {route_list} end
local mode = current("en_mode", "redir-host")
if mode:match("^fake%-ip") then mode = "fake-ip" else mode = "redir-host" end

local data = {
	proxy_mode = current("proxy_mode", "rule"),
	en_mode = mode,
	debian_tun_stack = current("debian_tun_stack"),
	disable_quic_go_gso = current("disable_quic_go_gso", "0"),
	route_exclude_text = table.concat(route_list, "\n"),
	ipv6_enable = current("ipv6_enable", "0"),
	ipv6_dns = current("ipv6_dns", "0"),
	cn_port = current("cn_port", "9090"),
	dashboard_password = current("dashboard_password", ""),
	debian_geo_auto_update = current("debian_geo_auto_update"),
	debian_geo_update_interval = current("debian_geo_update_interval"),
	geo_custom_url = current("geo_custom_url", "0"),
	geoip_custom_url = current("geoip_custom_url", "0"),
	geosite_custom_url = current("geosite_custom_url", "0"),
	geoasn_custom_url = current("geoasn_custom_url", "0"),
	auto_restart = current("auto_restart", "0"),
	auto_restart_week_time = current("auto_restart_week_time", "1"),
	auto_restart_day_time = current("auto_restart_day_time", "0"),
	stream_auto_select = current("stream_auto_select", "0"),
	stream_auto_select_interval = current("stream_auto_select_interval", "30"),
	stream_auto_select_logic = current("stream_auto_select_logic", "urltest"),
	stream_auto_select_expand_group = current("stream_auto_select_expand_group", "0"),
	stream_auto_select_close_con = current("stream_auto_select_close_con", "1"),
}

local services = {
	{"netflix", "Netflix"}, {"disney", "Disney Plus"}, {"hbo_max", "HBO Max"},
	{"ytb", "YouTube Premium"}, {"tvb_anywhere", "TVB Anywhere+"},
	{"prime_video", "Amazon Prime Video"}, {"dazn", "DAZN"},
	{"paramount_plus", "Paramount Plus"}, {"discovery_plus", "Discovery Plus"},
	{"bilibili", "Bilibili"}, {"google_not_cn", "Google"}, {"openai", "OpenAI"},
	{"claude", "Claude"}, {"gemini", "Gemini"}, {"bahamut", "Bahamut Anime"},
	{"spotify", "Spotify"}, {"steam", "Steam"},
}
for _, service in ipairs(services) do
	local key = service[1]
	data["stream_auto_select_" .. key] = current("stream_auto_select_" .. key, "0")
	for _, filter in ipairs({"group", "region", "node"}) do
		if key ~= "google_not_cn" or filter ~= "region" then
			local name = "stream_auto_select_" .. filter .. "_key_" .. key
			data[name] = current(name, "")
		end
	end
end

local form = SimpleForm(
	"debian_openclash_settings", translate("Plugin Settings"),
	"当前配置的覆写模块中的对应设置优先生效。", data
)
form.submit = translate("Save & Apply")
form.reset = false
local section = form:section(SimpleSection)
section.template = "openclash/debian-settings-section"
section:tab("operation", translate("Operation Mode"))
section:tab("traffic", translate("Traffic Control"))
section:tab("dns", "DNS " .. translate("Settings"))
section:tab("stream", translate("Streaming Enhance"))
section:tab("dashboard", translate("Dashboard Settings"))
section:tab("ipv6", translate("IPv6 Settings"))
section:tab("geo", translate("GEO Update"))
section:tab("restart", translate("Auto Restart"))

local option = section:taboption("operation", ListValue, "proxy_mode", translate("Proxy Mode"))
option:value("rule", translate("Rule Proxy Mode"))
option:value("global", translate("Global Proxy Mode"))
option:value("direct", translate("Direct Proxy Mode"))
option.rmempty = false

option = section:taboption("operation", ListValue, "debian_tun_stack", translate("Select Stack Type"))
option:value("system", "System")
option:value("gvisor", "gVisor")
option:value("mixed", "Mixed")
option.rmempty = false
option.description = "TUN"

option = section:taboption("operation", Flag, "disable_quic_go_gso", translate("Disable quic-go GSO Support"))
option.rmempty = false
option.description = "修改此项时将重启 Mihomo。"

option = section:taboption("traffic", Value, "route_exclude_text", "TUN 直连网段")
option.template = "cbi/tvalue"
option.rows = 8
option.wrap = "off"
option.rmempty = true
option.description = "每行一个 IPv4 或 IPv6 CIDR，目标地址在列表中的流量不会进入 TUN。"
function option.validate(self, value)
	value = value:gsub("\r\n?", "\n")
	for item in value:gmatch("[^\n]+") do
		item = item:match("^%s*(.-)%s*$")
		if item ~= "" and not datatype.cidr4(item) and not datatype.cidr6(item) then
			return nil, "请输入有效的 CIDR 网段"
		end
	end
	return value
end

option = section:taboption("dns", ListValue, "en_mode", "DNS 模式")
option:value("redir-host", "Redir-Host")
option:value("fake-ip", "Fake-IP")
option.rmempty = false

option = section:taboption("stream", Flag, "stream_auto_select", translate("Auto Select Unlock Proxy"))
option.rmempty = false
option.description = "检测可能切换策略组节点，并产生测试流量。"

option = section:taboption("stream", Value, "stream_auto_select_interval", translate("Auto Select Interval(min)"))
option.rmempty = false
function option.validate(self, value)
	if type(value) == "string" and value:match("^%d+$") and tonumber(value) >= 1 and tonumber(value) <= 10080 then
		return value
	end
	return nil, "请输入 1–10080 分钟"
end

option = section:taboption("stream", ListValue, "stream_auto_select_logic", translate("Auto Select Logic"))
option:value("urltest", translate("Urltest"))
option:value("random", translate("Random"))
option.rmempty = false
option = section:taboption("stream", Flag, "stream_auto_select_expand_group", translate("Expand Group"))
option.rmempty = false
option = section:taboption("stream", Flag, "stream_auto_select_close_con", translate("Close Old Connections"))
option.rmempty = false

local optional_keys = {}
local filter_owners = {}
for _, service in ipairs(services) do
	local key, title = service[1], service[2]
	local enabled_key = "stream_auto_select_" .. key
	option = section:taboption("stream", Flag, enabled_key, title)
	option.rmempty = false
	for _, filter in ipairs({
		{"group", translate("Group Filter")},
		{"region", translate("Unlock Region Filter")},
		{"node", translate("Unlock Nodes Filter")},
	}) do
		if key ~= "google_not_cn" or filter[1] ~= "region" then
			local name = "stream_auto_select_" .. filter[1] .. "_key_" .. key
			local field = section:taboption("stream", Value, name, title .. " · " .. filter[2])
			field.rmempty = true
			field.description = "正则表达式"
			field:depends(enabled_key, "1")
			function field.validate(self, value)
				if type(value) ~= "string" or #value > 200 or value:find("[%c]") then
					return nil, "请输入不超过 200 字的正则表达式"
				end
				local cmd = "ruby -e 'Regexp.new(ARGV[0], Regexp::IGNORECASE)' " .. UTIL.shellquote(value) .. " >/dev/null 2>&1"
				if SYS.call(cmd) ~= 0 then return nil, "正则表达式无效" end
				return value
			end
			optional_keys[name] = true
			filter_owners[name] = enabled_key
		end
	end
end

option = section:taboption("dashboard", Value, "cn_port", translate("Dashboard Port"))
option.datatype = "port"
option.rmempty = false
option.description = "修改控制接口端口或密钥时将重启 Mihomo。"
function option.validate(self, value)
	if type(value) ~= "string" or not value:match("^%d+$") or not datatype.port(value) or tonumber(value) < 1 then
		return nil, "请输入 1–65535 的端口"
	end
	return value
end

option = section:taboption("dashboard", Value, "dashboard_password", translate("Dashboard Secret"))
option.password = true
option.rmempty = false
option.description = "8–128 位字母、数字或 - _ ."
function option.validate(self, value)
	if type(value) ~= "string" or #value < 8 or #value > 128 or value:find("[^A-Za-z0-9_.-]") then
		return nil, "请输入 8–128 位字母、数字或 - _ ."
	end
	return value
end

option = section:taboption("ipv6", Flag, "ipv6_enable", translate("Proxy IPv6 Traffic"))
option.rmempty = false
option = section:taboption("ipv6", Flag, "ipv6_dns", translate("IPv6 DNS Resolve"))
option.rmempty = false

option = section:taboption("geo", ListValue, "debian_geo_auto_update", "自动更新 GEO 数据")
option:value("1", translate("Enable"))
option:value("0", translate("Disable"))
option:value("source", "使用配置文件设置")
option.rmempty = false
option.description = "由 Mihomo 自动更新 GEO 数据。"

option = section:taboption("geo", Value, "debian_geo_update_interval", "GEO 更新间隔（小时）")
option:value("source", "使用配置文件设置")
option:value("24", "24")
option:value("72", "72")
option.rmempty = false
function option.validate(self, value)
	if value == "source" then return value end
	if type(value) == "string" and value:match("^%d+$") and tonumber(value) >= 1 and tonumber(value) <= 8760 then
		return value
	end
	return nil, "请输入 1–8760 小时，或 source"
end

for _, item in ipairs({
	{"geo_custom_url", "GeoIP MMDB 下载地址"},
	{"geoip_custom_url", "GeoIP Dat 下载地址"},
	{"geosite_custom_url", "GeoSite 下载地址"},
	{"geoasn_custom_url", "Geo ASN 下载地址"},
}) do
	local field = section:taboption("geo", Value, item[1], item[2])
	field:value("0", "使用配置文件设置")
	field.rmempty = false
	function field.validate(self, value)
		if value == "0" then return value end
		if type(value) ~= "string" or #value > 2048 or value:find("[%c%s'\"\\`$<>]") then
			return nil, "请输入有效的 HTTP 或 HTTPS 地址"
		end
		local authority = value:match("^https?://([^/%?#]+)")
		if not authority or authority:find("@", 1, true) then
			return nil, "请输入有效的 HTTP 或 HTTPS 地址"
		end
		local host, port = authority:match("^%[([^%]]+)%]:(%d+)$")
		if not host then host = authority:match("^%[([^%]]+)%]$") end
		if not host then host, port = authority:match("^([^:]+):(%d+)$") end
		if not host then host = authority:match("^([^:]+)$") end
		if not host or not datatype.host(host) or (port and (tonumber(port) < 1 or tonumber(port) > 65535)) then
			return nil, "请输入有效的 HTTP 或 HTTPS 地址"
		end
		return value
	end
end

option = section:taboption("restart", Flag, "auto_restart", translate("Auto Restart"))
option.rmempty = false
option = section:taboption("restart", ListValue, "auto_restart_week_time", translate("Restart Time (Every Week)"))
option:value("*", translate("Every Day"))
option:value("1", translate("Every Monday"))
option:value("2", translate("Every Tuesday"))
option:value("3", translate("Every Wednesday"))
option:value("4", translate("Every Thursday"))
option:value("5", translate("Every Friday"))
option:value("6", translate("Every Saturday"))
option:value("0", translate("Every Sunday"))
option.rmempty = false
option = section:taboption("restart", ListValue, "auto_restart_day_time", translate("Restart time (every day)"))
for hour = 0, 23 do option:value(tostring(hour), string.format("%02d:00", hour)) end
option.rmempty = false

local keys = {
	"proxy_mode", "en_mode", "operation_mode", "debian_tun_stack", "debian_route_exclude",
	"disable_quic_go_gso", "ipv6_enable", "ipv6_dns", "cn_port", "dashboard_password",
	"debian_geo_auto_update", "debian_geo_update_interval",
	"geo_custom_url", "geoip_custom_url", "geosite_custom_url", "geoasn_custom_url",
	"auto_restart", "auto_restart_week_time", "auto_restart_day_time",
	"stream_auto_select", "stream_auto_select_interval", "stream_auto_select_logic",
	"stream_auto_select_expand_group", "stream_auto_select_close_con",
}
for _, service in ipairs(services) do
	table.insert(keys, "stream_auto_select_" .. service[1])
end
for key in pairs(optional_keys) do table.insert(keys, key) end

local function same_value(a, b)
	if type(a) ~= type(b) then return false end
	if type(a) ~= "table" then return a == b end
	if #a ~= #b then return false end
	for i = 1, #a do if a[i] ~= b[i] then return false end end
	return true
end

local function set_value(key, value, working)
	if type(value) == "table" and #value == 0 then value = nil end
	if same_value(working[key], value) then return end
	if value == nil or (type(value) == "table" and #value == 0) then
		if working[key] ~= nil then
			assert(uci:delete("openclash", "config", key))
		end
	else
		assert(uci:set("openclash", "config", key, value))
	end
	working[key] = value
end

function form.handle(self, state, values)
	if state ~= FORM_VALID then return true, state end
	for _, key in ipairs(keys) do
		if key ~= "operation_mode" and key ~= "debian_route_exclude" and not optional_keys[key] and values[key] == nil then
			self.errmessage = "请填写所有必填设置"
			return true, FORM_INVALID
		end
	end
	if values.ipv6_dns == "1" and values.ipv6_enable ~= "1" then
		self.errmessage = "启用 IPv6 DNS 前，请先启用 IPv6 流量代理"
		return true, FORM_INVALID
	end
	values.operation_mode = values.en_mode
	values.debian_route_exclude = {}
	for item in (values.route_exclude_text or ""):gmatch("[^\n]+") do
		item = item:match("^%s*(.-)%s*$")
		if item ~= "" then table.insert(values.debian_route_exclude, item) end
	end
	local previous = uci:get_all("openclash", "config")
	if type(previous) ~= "table" then
		self.errmessage = "无法读取 OpenClash 设置"
		return true, FORM_INVALID
	end
	local working = {}
	for key, value in pairs(previous) do working[key] = value end
	for key, owner in pairs(filter_owners) do
		if values[owner] ~= "1" then values[key] = previous[key] end
	end
	local ok, err = pcall(function()
		for _, key in ipairs(keys) do set_value(key, values[key], working) end
		assert(uci:commit("openclash"))
		local output = SYS.exec("/etc/init.d/openclash restart 2>&1; printf '\\n__STACKPILOT_EXIT_%s' \"$?\"")
		local message, code = output:match("^(.*)\n__STACKPILOT_EXIT_(%d+)%s*$")
		if code ~= "0" then error(message and message ~= "" and message or "无法应用设置", 0) end
	end)
	if not ok then
		local restored, restore_error = pcall(function()
			for _, key in ipairs(keys) do set_value(key, previous[key], working) end
			assert(uci:commit("openclash"))
		end)
		local message = "应用失败：" .. tostring(err)
		if not restored then message = message .. "；设置恢复失败：" .. tostring(restore_error) end
		self.errmessage = UTIL.pcdata(message)
		return true, FORM_INVALID
	end
	self.message = "设置已保存并应用"
	return true, FORM_VALID
end

return form
