from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.models import AppInstance, Server, ZoraxyConnection, utcnow
from app.services import docker_target
from app.services.credential_service import decrypt_secret, encrypt_secret
from app.services.docker_service import list_compose_projects, list_containers
from app.services.runner_service import is_local_server


_META_CSRF_RE = re.compile(
    r'<meta\b[^>]*\bname=["\']zoraxy\.csrf\.Token["\'][^>]*\bcontent=["\']([^"\']*)["\']'
    r'|<meta\b[^>]*\bcontent=["\']([^"\']*)["\'][^>]*\bname=["\']zoraxy\.csrf\.Token["\']',
    re.IGNORECASE,
)
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)
_SECRET_KV_RE = re.compile(
    r"(?i)(['\"]?)\b(zoraxy_csrf|zoraxy|x-csrf-token|password|passwd|secret|token|set-cookie|cookie|authorization)\b\1"
    r"\s*([:=])\s*(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)
_QUERY_SECRET_RE = re.compile(r"(?i)(password|passwd|token|secret)=([^&\s]+)")

_SIDECAR_HINTS = (
    "postgres",
    "postgresql",
    "redis",
    "valkey",
    "etcd",
    "minio",
    "mariadb",
    "mysql",
    "mosquitto",
    "grafana",
    "machine-learning",
    "worker",
)
_GENERIC_APP_KEYS = {"compose-project", "associated-container", "system-service", "app"}
_DOMAIN_SLUG_ALIASES: dict[str, set[str]] = {
    "1panel": {"1panel", "1p"},
    "openlist": {"openlist", "list"},
    "neko": {"neko", "neko-master", "noke"},
    "neko-master": {"neko", "neko-master", "noke"},
}
_LOCAL_ORIGIN_HOSTS = {"127.0.0.1", "localhost", "::1", "host.docker.internal"}


class ZoraxyError(Exception):
    def __init__(self, message: str, *, status_code: int = status.HTTP_502_BAD_GATEWAY) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class ZoraxyAuthError(ZoraxyError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=status.HTTP_401_UNAUTHORIZED)


class ZoraxyNotFoundError(ZoraxyError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=status.HTTP_404_NOT_FOUND)


def sanitize_error_message(raw: object, *, secrets_to_redact: Iterable[str] = ()) -> str:
    text = str(raw or "").strip()
    if not text:
        return "Zoraxy 请求失败"
    for secret in sorted({str(item) for item in secrets_to_redact if item}, key=len, reverse=True):
        text = text.replace(secret, "<redacted>")
    text = _SECRET_KV_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{match.group(1)}{match.group(3)}<redacted>",
        text,
    )
    text = _QUERY_SECRET_RE.sub(lambda match: f"{match.group(1)}=<redacted>", text)
    text = re.sub(r"[\r\n\t]+", " ", text).strip()
    return text[:500] or "Zoraxy 请求失败"


def normalize_base_url(raw: str) -> str:
    value = str(raw or "").strip()
    if not value or any(ch.isspace() for ch in value):
        raise ValueError("Zoraxy 地址不能为空且不能包含空白字符")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Zoraxy 地址必须是有效的 http:// 或 https:// 地址")
    if parsed.query or parsed.fragment:
        raise ValueError("Zoraxy 地址不能包含查询参数或锚点")
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def normalize_http_url(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = str(raw).strip()
    if not value:
        return None
    if len(value) > 500 or any(ch.isspace() for ch in value):
        raise ValueError("访问地址格式无效")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("访问地址必须是有效的 http:// 或 https:// URL")
    if parsed.path == "/" and not parsed.query and not parsed.fragment:
        return f"{parsed.scheme}://{parsed.netloc}"
    return value


def normalize_domain(raw: str) -> str:
    value = str(raw or "").strip().lower().rstrip(".")
    if not value or not _DOMAIN_RE.fullmatch(value):
        raise ValueError("域名格式无效")
    return value


def build_access_url(
    domain: str,
    *,
    bypass_global_tls: bool,
    global_tls: bool,
    public_scheme: str = "https",
) -> str:
    normalized_domain = normalize_domain(domain)
    if bypass_global_tls or not global_tls:
        scheme = "http"
    else:
        scheme = public_scheme if public_scheme in {"http", "https"} else "https"
    return f"{scheme}://{normalized_domain}"


def _bool_str(value: bool) -> str:
    return "true" if value else "false"


def _extract_csrf_token(html: str) -> str:
    match = _META_CSRF_RE.search(html or "")
    token = (match.group(1) or match.group(2) or "").strip() if match else ""
    if not token:
        raise ZoraxyAuthError("无法从 Zoraxy 页面获取 CSRF 令牌")
    return token


def _is_login_redirect(response: httpx.Response) -> bool:
    if response.status_code not in {301, 302, 303, 307, 308}:
        return False
    location = response.headers.get("location", "").lower()
    return response.status_code == 307 or "login" in location or not location


class ZoraxyClient:
    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        verify_tls: bool = True,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.username = username.strip()
        self.password = password
        self.verify_tls = bool(verify_tls)
        self.timeout = timeout
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._csrf_token: str = ""
        self._logged_in: bool = False

    async def __aenter__(self) -> ZoraxyClient:
        kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "verify": self.verify_tls,
            "timeout": self.timeout,
            "follow_redirects": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        self._client = httpx.AsyncClient(**kwargs)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("ZoraxyClient must be used inside 'async with'")
        return self._client

    def _secrets(self) -> tuple[str, ...]:
        items = [self.password, self._csrf_token]
        if self._client is not None:
            for cookie_name in ("Zoraxy", "zoraxy_csrf"):
                val = self._client.cookies.get(cookie_name)
                if val:
                    items.append(val)
        return tuple(item for item in items if item)

    async def login(self) -> None:
        client = self._http()
        self._csrf_token = ""
        try:
            login_page = await client.get("/login.html")
        except httpx.HTTPError as exc:
            raise ZoraxyError(
                f"无法连接 Zoraxy：{sanitize_error_message(exc, secrets_to_redact=self._secrets())}",
                status_code=status.HTTP_502_BAD_GATEWAY,
            ) from exc
        if login_page.status_code != 200:
            raise ZoraxyError(
                f"Zoraxy 登录页面返回异常状态 HTTP {login_page.status_code}",
                status_code=status.HTTP_502_BAD_GATEWAY,
            )
        csrf_token = _extract_csrf_token(login_page.text)
        self._csrf_token = csrf_token
        try:
            auth_resp = await client.post(
                "/api/auth/login",
                headers={"X-CSRF-Token": csrf_token},
                data={
                    "username": self.username,
                    "password": self.password,
                    "rmbme": "false",
                },
            )
        except httpx.HTTPError as exc:
            raise ZoraxyError(
                f"Zoraxy 登录请求失败：{sanitize_error_message(exc, secrets_to_redact=self._secrets())}",
                status_code=status.HTTP_502_BAD_GATEWAY,
            ) from exc
        if auth_resp.status_code >= 400:
            raise ZoraxyAuthError(f"Zoraxy 登录失败 (HTTP {auth_resp.status_code})")
        body_text = auth_resp.text.strip()
        if body_text:
            try:
                parsed = auth_resp.json()
            except ValueError:
                parsed = body_text
            if isinstance(parsed, dict) and parsed.get("error"):
                raise ZoraxyAuthError(
                    sanitize_error_message(parsed["error"], secrets_to_redact=self._secrets())
                )
            if isinstance(parsed, str) and parsed.upper() != "OK":
                raise ZoraxyAuthError(
                    sanitize_error_message(parsed, secrets_to_redact=self._secrets())
                )
        try:
            home_resp = await client.get("/")
        except httpx.HTTPError as exc:
            raise ZoraxyError(
                f"Zoraxy 首页初始化失败：{sanitize_error_message(exc, secrets_to_redact=self._secrets())}",
                status_code=status.HTTP_502_BAD_GATEWAY,
            ) from exc
        if _is_login_redirect(home_resp) or home_resp.status_code in {401, 403}:
            raise ZoraxyAuthError("Zoraxy 认证未生效，请检查用户名或密码")
        if home_resp.status_code >= 400:
            raise ZoraxyError(
                f"Zoraxy 首页返回异常状态 HTTP {home_resp.status_code}",
                status_code=status.HTTP_502_BAD_GATEWAY,
            )
        self._csrf_token = _extract_csrf_token(home_resp.text)
        self._logged_in = True

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        retry_on_auth: bool = True,
    ) -> Any:
        if not self._logged_in or not self._csrf_token:
            await self.login()

        client = self._http()
        headers: dict[str, str] = {}
        if method.upper() in {"POST", "PUT", "DELETE", "PATCH"}:
            headers["X-CSRF-Token"] = self._csrf_token

        try:
            response = await client.request(method, path, params=params, data=data, headers=headers)
        except httpx.HTTPError as exc:
            raise ZoraxyError(
                f"Zoraxy 请求失败：{sanitize_error_message(exc, secrets_to_redact=self._secrets())}",
                status_code=status.HTTP_502_BAD_GATEWAY,
            ) from exc

        if response.status_code in {307, 401, 403} or _is_login_redirect(response):
            if retry_on_auth:
                self._logged_in = False
                self._csrf_token = ""
                client.cookies.clear()
                await self.login()
                return await self._request(method, path, params=params, data=data, retry_on_auth=False)
            raise ZoraxyAuthError("Zoraxy 会话认证失败或权限不足")

        if response.status_code >= 400:
            raise ZoraxyError(
                f"Zoraxy 接口错误 (HTTP {response.status_code})",
                status_code=status.HTTP_502_BAD_GATEWAY,
            )

        raw_text = response.text.strip()
        if not raw_text:
            return None
        try:
            payload = response.json()
        except ValueError:
            return raw_text
        if isinstance(payload, dict) and payload.get("error"):
            raise ZoraxyError(
                sanitize_error_message(payload["error"], secrets_to_redact=self._secrets()),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        return payload

    async def check_global_tls(self) -> bool:
        result = await self._request("GET", "/api/cert/tls")
        return bool(result)

    async def list_raw_rules(self) -> list[dict[str, Any]]:
        result = await self._request("GET", "/api/proxy/list", params={"type": "host"})
        if result is None:
            return []
        if not isinstance(result, list):
            raise ZoraxyError("Zoraxy 代理规则返回格式无效", status_code=status.HTTP_502_BAD_GATEWAY)
        return [item for item in result if isinstance(item, dict)]

    async def get_raw_rule(self, domain: str) -> dict[str, Any] | None:
        normalized = normalize_domain(domain)
        for item in await self.list_raw_rules():
            root = str(item.get("RootOrMatchingDomain") or "").strip().lower().rstrip(".")
            if root == normalized:
                return item
        return None

    async def add_rule(
        self,
        *,
        domain: str,
        upstream: str,
        require_tls: bool = False,
        skip_cert_validation: bool = False,
        bypass_global_tls: bool = False,
        websocket_enabled: bool = True,
        skip_ws_origin_check: bool = True,
        tags: list[str] | None = None,
    ) -> Any:
        tag_str = ",".join(str(t).strip() for t in (tags or []) if str(t).strip())
        return await self._request(
            "POST",
            "/api/proxy/add",
            data={
                "type": "host",
                "rootname": domain,
                "ep": upstream,
                "tls": _bool_str(require_tls),
                "tlsval": _bool_str(skip_cert_validation),
                "bpwsorg": _bool_str(skip_ws_origin_check),
                "bypassGlobalTLS": _bool_str(bypass_global_tls),
                "disableWebSocket": _bool_str(not websocket_enabled),
                "websocketTimeout": "0",
                "enableTimeoutRefreshOnActivity": "false",
                "enableConnectSupport": "false",
                "bauth": "false",
                "rate": "false",
                "ratenum": "1000",
                "cred": "[]",
                "access": "default",
                "stickysess": "false",
                "tags": tag_str,
                "enableUtm": "false",
                "utmURI": "",
                "disableLog": "false",
                "dStatisticCollection": "false",
                "blockCommonExploits": "false",
                "blockAICrawlers": "false",
                "mitigationAction": "0",
            },
        )

    async def set_hostname(self, old_hostname: str, new_hostname: str) -> Any:
        return await self._request(
            "POST",
            "/api/proxy/setHostname",
            data={"oldHostname": old_hostname, "newHostname": new_hostname},
        )

    async def list_upstreams(self, domain: str) -> dict[str, Any]:
        result = await self._request(
            "GET",
            "/api/proxy/upstream/list",
            params={"type": "host", "ep": domain},
        )
        if not isinstance(result, dict):
            return {"ActiveOrigins": [], "InactiveOrigins": []}
        return result

    async def add_upstream(
        self,
        *,
        domain: str,
        origin: str,
        require_tls: bool = False,
        skip_cert_validation: bool = False,
        skip_ws_origin_check: bool = True,
        active: bool = True,
        max_conn: int = 0,
        resp_timeout: int = 0,
    ) -> Any:
        return await self._request(
            "POST",
            "/api/proxy/upstream/add",
            data={
                "ep": domain,
                "origin": origin,
                "tls": _bool_str(require_tls),
                "tlsval": _bool_str(skip_cert_validation),
                "bpwsorg": _bool_str(skip_ws_origin_check),
                "active": _bool_str(active),
                "maxconn": str(max_conn),
                "respt": str(resp_timeout),
            },
        )

    async def update_upstream(
        self,
        *,
        domain: str,
        old_origin: str,
        payload_dict: dict[str, Any],
        active: bool = True,
    ) -> Any:
        return await self._request(
            "POST",
            "/api/proxy/upstream/update",
            data={
                "ep": domain,
                "origin": old_origin,
                "payload": json.dumps(payload_dict, separators=(",", ":")),
                "active": _bool_str(active),
            },
        )

    async def edit_rule(
        self,
        raw_rule: dict[str, Any],
        *,
        domain: str,
        bypass_global_tls: bool | None = None,
        websocket_enabled: bool | None = None,
        tags: list[str] | None = None,
    ) -> Any:
        existing_tags = [str(t).strip() for t in (raw_rule.get("Tags") or []) if str(t).strip()]
        effective_tags = (
            [str(t).strip() for t in tags if str(t).strip()]
            if tags is not None
            else existing_tags
        )
        effective_bypass_tls = (
            bypass_global_tls
            if bypass_global_tls is not None
            else bool(raw_rule.get("BypassGlobalTLS", False))
        )
        effective_disable_ws = (
            (not websocket_enabled)
            if websocket_enabled is not None
            else bool(raw_rule.get("DisableWebSocket"))
        )
        auth_provider = raw_rule.get("AuthenticationProvider")
        if isinstance(auth_provider, dict):
            auth_method = auth_provider.get("AuthMethod")
            auth_provider_value = str(0 if auth_method is None else auth_method)
        else:
            raw_auth = str(raw_rule.get("AuthProvider") or "").strip()
            auth_provider_value = raw_auth if raw_auth.isdigit() else "0"

        if "RequireRateLimit" in raw_rule or "EnableRateLimit" in raw_rule:
            rate_enabled = bool(raw_rule.get("RequireRateLimit", raw_rule.get("EnableRateLimit", False)))
        else:
            raw_rate = raw_rule.get("RateLimit", False)
            rate_enabled = raw_rate if isinstance(raw_rate, bool) else False

        rate_num = raw_rule.get("RateLimitMaxConn", raw_rule.get("RateNum"))
        if rate_num is None and isinstance(raw_rule.get("RateLimit"), int) and not isinstance(raw_rule.get("RateLimit"), bool):
            rate_num = raw_rule.get("RateLimit")

        data: dict[str, str] = {
            "type": "host",
            "rootname": domain,
            "bpgtls": _bool_str(effective_bypass_tls),
            "disableWebSocket": _bool_str(effective_disable_ws),
            "enableUpgradeForwarding": _bool_str(bool(raw_rule.get("EnableUpgradeForwarding", False))),
            "enableConnectSupport": _bool_str(bool(raw_rule.get("EnableConnectSupport", False))),
            "ss": _bool_str(bool(raw_rule.get("UseStickySession", raw_rule.get("StickySession", False)))),
            "dutm": _bool_str(bool(raw_rule.get("DisableUptimeMonitor", False))),
            "utmURI": str(raw_rule.get("UptimeMonitorURI") or raw_rule.get("UtmURI") or ""),
            "dAutoFallback": _bool_str(bool(raw_rule.get("DisableAutoFallback", False))),
            "authprovider": auth_provider_value,
            "rate": _bool_str(rate_enabled),
            "ratenum": str(rate_num if rate_num is not None else 1000),
            "dChunkedEnc": _bool_str(
                bool(raw_rule.get("DisableChunkedTransferEncoding", raw_rule.get("DisableChunkedEncoding", False)))
            ),
            "forceHTTP11": _bool_str(bool(raw_rule.get("ForceHTTP11", False))),
            "websocketTimeout": str(raw_rule.get("WebsocketTimeout", 0) or 0),
            "enableTimeoutRefreshOnActivity": _bool_str(
                bool(raw_rule.get("EnableTimeoutRefreshOnActivity", False))
            ),
            "dLogging": _bool_str(bool(raw_rule.get("DisableLogging", raw_rule.get("DisableLog", False)))),
            "dStatisticCollection": _bool_str(bool(raw_rule.get("DisableStatisticCollection", False))),
            "blockCommonExploits": _bool_str(bool(raw_rule.get("BlockCommonExploits", False))),
            "blockAICrawlers": _bool_str(bool(raw_rule.get("BlockAICrawlers", False))),
            "mitigationAction": str(raw_rule.get("MitigationAction", 0) or 0),
            "captcha": _bool_str(bool(raw_rule.get("RequireCaptcha", False))),
            "tags": ",".join(effective_tags),
        }
        captcha_cfg = raw_rule.get("CaptchaConfig")
        if isinstance(captcha_cfg, dict):
            for ck, cv in captcha_cfg.items():
                if cv is None or not isinstance(cv, (bool, int, str)):
                    continue
                form_key = ck if ck.lower().startswith("captcha") else f"captcha{ck[0].upper()}{ck[1:]}"
                data[form_key] = _bool_str(cv) if isinstance(cv, bool) else str(cv)
        for key, value in raw_rule.items():
            if key.lower().startswith("captcha") and isinstance(value, (bool, int, str)):
                form_key = key[0].lower() + key[1:]
                data[form_key] = _bool_str(value) if isinstance(value, bool) else str(value)
        return await self._request("POST", "/api/proxy/edit", data=data)

    async def toggle_rule(self, domain: str, enabled: bool) -> Any:
        return await self._request(
            "POST",
            "/api/proxy/toggle",
            data={"ep": domain, "enable": _bool_str(enabled)},
        )

    async def delete_rule(self, domain: str) -> Any:
        return await self._request("POST", "/api/proxy/del", data={"ep": domain})


def _normalize_origin_item(item: dict[str, Any], *, active: bool) -> dict[str, Any]:
    return {
        "origin": str(item.get("OriginIpOrDomain") or "").strip(),
        "require_tls": bool(item.get("RequireTLS", False)),
        "skip_cert_validation": bool(item.get("SkipCertValidations", False)),
        "skip_ws_origin_check": bool(item.get("SkipWebSocketOriginCheck", False)),
        "active": active,
        "weight": int(item.get("Weight") or 0),
        "max_conn": int(item.get("MaxConn") or 0),
        "resp_timeout": int(item.get("RespTimeout") or 0),
    }


def normalize_zoraxy_rule(
    raw: dict[str, Any],
    *,
    matched_instance_id: int | None = None,
    matched_instance_name: str | None = None,
) -> dict[str, Any]:
    active_raw = [item for item in (raw.get("ActiveOrigins") or []) if isinstance(item, dict)]
    inactive_raw = [item for item in (raw.get("InactiveOrigins") or []) if isinstance(item, dict)]
    upstreams = [
        *[_normalize_origin_item(item, active=True) for item in active_raw],
        *[_normalize_origin_item(item, active=False) for item in inactive_raw],
    ]
    primary = upstreams[0] if upstreams else None
    domain = str(raw.get("RootOrMatchingDomain") or "").strip()
    aliases = [str(item).strip() for item in (raw.get("MatchingDomainAlias") or []) if str(item).strip()]
    tags = [str(item).strip() for item in (raw.get("Tags") or []) if str(item).strip()]
    return {
        "domain": domain,
        "aliases": aliases,
        "upstream": primary["origin"] if primary else "",
        "upstreams": upstreams,
        "enabled": not bool(raw.get("Disabled", False)),
        "require_tls": primary["require_tls"] if primary else False,
        "skip_cert_validation": primary["skip_cert_validation"] if primary else False,
        "bypass_global_tls": bool(raw.get("BypassGlobalTLS", False)),
        "websocket_enabled": not bool(raw.get("DisableWebSocket")),
        "skip_ws_origin_check": primary["skip_ws_origin_check"] if primary else False,
        "tags": tags,
        "matched_instance_id": matched_instance_id,
        "matched_instance_name": matched_instance_name,
    }


def serialize_connection(record: ZoraxyConnection | None) -> dict[str, Any]:
    if record is None:
        return {
            "configured": False,
            "id": None,
            "name": "Zoraxy",
            "base_url": "",
            "username": "",
            "has_password": False,
            "verify_tls": True,
            "public_scheme": "https",
            "status": "unconfigured",
            "last_error": None,
            "last_synced_at": None,
            "updated_at": None,
        }
    return {
        "configured": True,
        "id": record.id,
        "name": record.name,
        "base_url": record.base_url,
        "username": record.username,
        "has_password": bool(record.encrypted_password),
        "verify_tls": record.verify_tls,
        "public_scheme": record.public_scheme,
        "status": record.status,
        "last_error": record.last_error,
        "last_synced_at": record.last_synced_at,
        "updated_at": record.updated_at,
    }


async def get_zoraxy_connection(session: AsyncSession) -> ZoraxyConnection | None:
    return await session.scalar(select(ZoraxyConnection).order_by(ZoraxyConnection.id.asc()))


async def require_zoraxy_connection(session: AsyncSession) -> ZoraxyConnection:
    record = await get_zoraxy_connection(session)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="尚未配置 Zoraxy 连接，请先保存连接凭据",
        )
    return record


def _decrypt_connection_password(record: ZoraxyConnection) -> str:
    try:
        return decrypt_secret(record.encrypted_password)
    except HTTPException as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Zoraxy 凭据无法解密，请重新保存连接配置",
        ) from exc


def build_client_for_connection(
    record: ZoraxyConnection,
    *,
    password_override: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ZoraxyClient:
    password = password_override if password_override is not None else _decrypt_connection_password(record)
    return ZoraxyClient(
        base_url=record.base_url,
        username=record.username,
        password=password,
        verify_tls=record.verify_tls,
        transport=transport,
    )


def _http_exception_from_zoraxy(exc: ZoraxyError, *, secrets_to_redact: Iterable[str] = ()) -> HTTPException:
    detail = sanitize_error_message(exc.message, secrets_to_redact=secrets_to_redact)
    return HTTPException(status_code=exc.status_code, detail=detail)


async def upsert_zoraxy_connection(
    session: AsyncSession,
    *,
    name: str = "Zoraxy",
    base_url: str,
    username: str,
    password: str | None = None,
    verify_tls: bool = True,
    public_scheme: str = "https",
    test_connection: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ZoraxyConnection:
    try:
        normalized_url = normalize_base_url(base_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    normalized_user = username.strip()
    if not normalized_user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Zoraxy 用户名不能为空")
    normalized_name = name.strip() or "Zoraxy"
    normalized_scheme = public_scheme if public_scheme in {"http", "https"} else "https"

    record = await get_zoraxy_connection(session)
    has_new_password = password is not None and password != ""
    if record is None:
        if not has_new_password or not str(password).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="首次配置 Zoraxy 连接时必须提供密码",
            )
        record = ZoraxyConnection(
            name=normalized_name,
            base_url=normalized_url,
            username=normalized_user,
            encrypted_password=encrypt_secret(str(password)),
            verify_tls=verify_tls,
            public_scheme=normalized_scheme,
            status="unchecked",
        )
    else:
        if has_new_password and not str(password).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Zoraxy 密码不能为空白字符",
            )
        record.name = normalized_name
        record.base_url = normalized_url
        record.username = normalized_user
        if has_new_password:
            record.encrypted_password = encrypt_secret(str(password))
        record.verify_tls = verify_tls
        record.public_scheme = normalized_scheme

    if test_connection:
        effective_password = str(password) if has_new_password else _decrypt_connection_password(record)
        try:
            async with ZoraxyClient(
                base_url=record.base_url,
                username=record.username,
                password=effective_password,
                verify_tls=record.verify_tls,
                transport=transport,
            ) as client:
                await client.login()
                await client.list_raw_rules()
                await client.check_global_tls()
            record.status = "connected"
            record.last_error = None
            record.last_synced_at = utcnow()
        except ZoraxyError as exc:
            record.status = "error"
            record.last_error = sanitize_error_message(exc.message, secrets_to_redact=[effective_password])
    else:
        record.status = "unchecked"
        record.last_error = None

    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record


async def delete_zoraxy_connection(session: AsyncSession) -> bool:
    existing = await get_zoraxy_connection(session)
    if existing is None:
        return False
    await session.execute(delete(ZoraxyConnection))
    await session.flush()
    return True


async def test_zoraxy_connection(
    session: AsyncSession,
    *,
    base_url: str | None = None,
    username: str | None = None,
    password: str | None = None,
    verify_tls: bool | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    record = await get_zoraxy_connection(session)
    effective_url = base_url if base_url is not None else (record.base_url if record else "")
    effective_user = username if username is not None else (record.username if record else "")
    effective_verify = verify_tls if verify_tls is not None else (record.verify_tls if record else True)
    has_override_password = password is not None and password != ""

    if not effective_url or not effective_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先配置或传入 Zoraxy 地址与用户名",
        )
    try:
        effective_url = normalize_base_url(effective_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if has_override_password:
        effective_password = str(password)
    elif record is not None:
        effective_password = _decrypt_connection_password(record)
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先配置或传入 Zoraxy 密码",
        )

    using_saved_target = (
        record is not None
        and base_url is None
        and username is None
        and not has_override_password
        and verify_tls is None
    )

    try:
        async with ZoraxyClient(
            base_url=effective_url,
            username=effective_user,
            password=effective_password,
            verify_tls=effective_verify,
            transport=transport,
        ) as client:
            await client.login()
            rules = await client.list_raw_rules()
            global_tls = await client.check_global_tls()
        if using_saved_target and record is not None:
            record.status = "connected"
            record.last_error = None
            record.last_synced_at = utcnow()
            session.add(record)
            await session.flush()
        return {
            "ok": True,
            "rule_count": len(rules),
            "global_tls": global_tls,
            "message": f"连接成功，已发现 {len(rules)} 条代理规则",
        }
    except ZoraxyError as exc:
        safe_msg = sanitize_error_message(exc.message, secrets_to_redact=[effective_password])
        if using_saved_target and record is not None:
            record.status = "error"
            record.last_error = safe_msg
            session.add(record)
            await session.flush()
        return {
            "ok": False,
            "rule_count": 0,
            "global_tls": False,
            "message": safe_msg,
        }


# ---------------------------------------------------------------------------
# AppInstance <-> Zoraxy rule matching
# ---------------------------------------------------------------------------


def _parse_origin_host_port(origin: str) -> tuple[str, int | None]:
    raw = str(origin or "").strip()
    if not raw:
        return "", None
    if raw.startswith(("http://", "https://")):
        parsed = urlsplit(raw)
        return (parsed.hostname or "").lower(), parsed.port
    if raw.startswith("["):
        end = raw.find("]")
        if end != -1:
            host = raw[1:end].lower()
            rest = raw[end + 1 :]
            if rest.startswith(":") and rest[1:].isdigit():
                return host, int(rest[1:])
            return host, None
    if ":" in raw:
        host_part, port_part = raw.rsplit(":", 1)
        if port_part.isdigit():
            return host_part.lower(), int(port_part)
    return raw.lower(), None


def _is_ip_literal(host: str) -> bool:
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _is_local_or_lan_host(host: str, server_host: str = "") -> bool:
    lowered = host.strip().lower()
    if not lowered:
        return False
    if lowered in _LOCAL_ORIGIN_HOSTS or (server_host and lowered == server_host.lower()):
        return True
    try:
        addr = ipaddress.ip_address(lowered)
        return addr.is_private or addr.is_loopback
    except ValueError:
        return False


def _normalize_instance_slugs(instance: AppInstance) -> list[str]:
    candidates: list[str] = []
    for raw in (instance.compose_project, instance.app_key, instance.name):
        token = str(raw or "").strip().lower()
        if not token:
            continue
        for prefix in ("stackpilot-app-", "stackpilot-compose-", "compose-", "big-bear-"):
            if token.startswith(prefix):
                token = token[len(prefix) :]
        token = token.replace("_", "-").replace(" ", "-")
        token = re.sub(r"-[0-9a-f]{8,}$", "", token)
        if token and token not in _GENERIC_APP_KEYS:
            candidates.append(token)
            head = token.split("-")[0]
            if head and head not in _GENERIC_APP_KEYS and head not in candidates:
                candidates.append(head)
    return candidates


def _is_sidecar_text(text: str, own_slugs: Iterable[str]) -> bool:
    lowered = text.lower()
    own = set(own_slugs)
    for hint in _SIDECAR_HINTS:
        if hint in own:
            continue
        if hint in lowered:
            return True
    return False


def _instance_runtime_context(
    instance: AppInstance,
    *,
    compose_projects_by_server: dict[int, list[dict[str, Any]]],
    containers_by_server: dict[int, list[dict[str, Any]]],
    servers_by_id: dict[int, Server],
) -> dict[str, Any]:
    config = instance.config or {}
    runtime = str(config.get("runtime") or "")
    slugs = _normalize_instance_slugs(instance)
    server = servers_by_id.get(instance.server_id)
    server_host = str(server.host).strip().lower() if server and server.host else ""

    containers: list[dict[str, Any]] = []
    if runtime == "compose":
        for project in compose_projects_by_server.get(instance.server_id, []):
            if project.get("name") == instance.compose_project:
                containers = list(project.get("containers") or [])
                break
    elif instance.container_name or config.get("container_id"):
        target_id = str(config.get("container_id") or "")
        target_name = str(instance.container_name or "").lstrip("/").lower()
        for container in containers_by_server.get(instance.server_id, []):
            if (target_id and str(container.get("id") or "") == target_id) or (
                target_name and str(container.get("name") or "").lstrip("/").lower() == target_name
            ):
                containers.append(container)

    primary_containers: list[dict[str, Any]] = []
    sidecar_containers: list[dict[str, Any]] = []
    published_ports: set[int] = set()
    if instance.host_port:
        published_ports.add(int(instance.host_port))
    if instance.url:
        _, url_port = _parse_origin_host_port(instance.url)
        if url_port:
            published_ports.add(url_port)

    for container in containers:
        c_name = str(container.get("name") or "").lstrip("/").lower()
        c_svc = str(container.get("compose_service") or "").lower()
        c_image = str(container.get("image") or "").lower()
        sidecar = _is_sidecar_text(f"{c_svc} {c_name} {c_image}", slugs)
        c_ports: list[tuple[int | None, int | None]] = []
        for port_entry in container.get("ports") or []:
            if not isinstance(port_entry, dict):
                continue
            raw_cport = str(port_entry.get("container") or "").split("/", 1)[0]
            cport = int(raw_cport) if raw_cport.isdigit() else None
            hport = int(port_entry["host_port"]) if port_entry.get("host_port") else None
            c_ports.append((cport, hport))
            if hport and not sidecar:
                published_ports.add(hport)
        record = {
            "names": {name for name in (c_name, c_svc, c_name.replace("_", "-")) if name},
            "ports": c_ports,
        }
        if sidecar:
            sidecar_containers.append(record)
        else:
            primary_containers.append(record)

    if not containers and instance.container_name:
        clean_name = instance.container_name.lstrip("/").lower()
        primary_containers.append(
            {
                "names": {clean_name, clean_name.replace("_", "-")},
                "ports": [(None, int(instance.host_port))] if instance.host_port else [],
            }
        )

    expanded_slugs: set[str] = set(slugs)
    for slug in slugs:
        expanded_slugs.update(_DOMAIN_SLUG_ALIASES.get(slug, ()))

    return {
        "instance": instance,
        "slugs": slugs,
        "expanded_slugs": expanded_slugs,
        "server_host": server_host,
        "primary_containers": primary_containers,
        "sidecar_containers": sidecar_containers,
        "published_ports": published_ports,
        "existing_access_host": (urlsplit(instance.access_url).hostname or "").lower() if instance.access_url else "",
    }


def _score_rule_instance_pair(rule: dict[str, Any], ctx: dict[str, Any]) -> tuple[int, str] | None:
    if not rule.get("enabled", True):
        return None
    domain = str(rule.get("domain") or "").strip().lower()
    if not domain:
        return None
    domain_label = domain.split(".", 1)[0]
    origins = [item.get("origin") for item in (rule.get("upstreams") or []) if item.get("active", True)]
    if not origins and rule.get("upstream"):
        origins = [rule["upstream"]]

    best: tuple[int, str] | None = None

    def consider(score: int, reason: str) -> None:
        nonlocal best
        if best is None or score > best[0]:
            best = (score, reason)

    for raw_origin in origins:
        origin_host, origin_port = _parse_origin_host_port(str(raw_origin or ""))
        if not origin_host:
            continue
        normalized_origin_host = origin_host.replace("_", "-")

        # Skip sidecar-only rules (e.g. teslamate-grafana -> grafana.example.com)
        if _is_sidecar_text(normalized_origin_host, ctx["slugs"]) and domain_label not in ctx["expanded_slugs"]:
            continue

        # 1. Container name / compose service + port
        for container in ctx["primary_containers"]:
            if origin_host in container["names"] or normalized_origin_host in container["names"]:
                ports = container["ports"]
                if origin_port and any(
                    origin_port == cport or origin_port == hport for cport, hport in ports
                ):
                    consider(100, "container_port")
                elif not ports or origin_port is None:
                    consider(85, "container_name")

        # 2. Host / LAN / docker-internal IP + published host_port
        if _is_local_or_lan_host(origin_host, ctx["server_host"]) and origin_port:
            if origin_port in ctx["published_ports"]:
                consider(90, "host_port")

        # 3. Unambiguous slug match (container-like origin name or host-network LAN IP:port)
        if origin_port and _is_local_or_lan_host(origin_host, ctx["server_host"]):
            if domain_label in ctx["expanded_slugs"]:
                # Avoid matching when instance already has published ports that differ
                if not ctx["published_ports"] or origin_port in ctx["published_ports"]:
                    consider(70, "slug_host_port")
        elif origin_port and not _is_local_or_lan_host(origin_host, ctx["server_host"]):
            # Docker unavailable fallback: match origin hostname token against instance slugs
            origin_tokens = {normalized_origin_host, *normalized_origin_host.split("-")}
            if (
                domain_label in ctx["expanded_slugs"]
                and any(slug in normalized_origin_host or slug in origin_tokens for slug in ctx["slugs"])
            ):
                consider(75, "slug_origin")

    if best is None and ctx["existing_access_host"] and ctx["existing_access_host"] == domain:
        consider(60, "access_url")

    return best


def match_rules_to_instances(
    rules: list[dict[str, Any]],
    instances: list[AppInstance],
    *,
    compose_projects_by_server: dict[int, list[dict[str, Any]]] | None = None,
    containers_by_server: dict[int, list[dict[str, Any]]] | None = None,
    servers_by_id: dict[int, Server] | None = None,
) -> dict[str, tuple[AppInstance, str]]:
    compose_map = compose_projects_by_server or {}
    container_map = containers_by_server or {}
    server_map = servers_by_id or {}

    contexts = [
        _instance_runtime_context(
            instance,
            compose_projects_by_server=compose_map,
            containers_by_server=container_map,
            servers_by_id=server_map,
        )
        for instance in instances
    ]

    candidates: list[tuple[int, str, AppInstance, str]] = []
    for rule in rules:
        domain = str(rule.get("domain") or "").strip().lower()
        if not domain:
            continue
        for ctx in contexts:
            scored = _score_rule_instance_pair(rule, ctx)
            if scored is not None:
                score, reason = scored
                candidates.append((score, domain, ctx["instance"], reason))

    candidates.sort(key=lambda item: (-item[0], item[2].id, item[1]))
    matched_rules: dict[str, tuple[AppInstance, str]] = {}
    used_instances: set[int] = set()
    for _score, domain, instance, reason in candidates:
        if domain in matched_rules or instance.id in used_instances:
            continue
        matched_rules[domain] = (instance, reason)
        used_instances.add(instance.id)
    return matched_rules


def match_rule_to_instance(
    rule: dict[str, Any],
    instances: list[AppInstance],
    *,
    compose_projects_by_server: dict[int, list[dict[str, Any]]] | None = None,
    containers_by_server: dict[int, list[dict[str, Any]]] | None = None,
    servers_by_id: dict[int, Server] | None = None,
) -> tuple[AppInstance, str] | None:
    matched = match_rules_to_instances(
        [rule],
        instances,
        compose_projects_by_server=compose_projects_by_server,
        containers_by_server=containers_by_server,
        servers_by_id=servers_by_id,
    )
    domain = str(rule.get("domain") or "").strip().lower()
    return matched.get(domain)


async def _collect_runtime_inventory(
    session: AsyncSession,
    instances: list[AppInstance],
) -> tuple[dict[int, list[dict[str, Any]]], dict[int, list[dict[str, Any]]], dict[int, Server]]:
    server_ids = sorted({item.server_id for item in instances})
    servers_by_id: dict[int, Server] = {}
    compose_projects_by_server: dict[int, list[dict[str, Any]]] = {}
    containers_by_server: dict[int, list[dict[str, Any]]] = {}

    if not server_ids:
        return compose_projects_by_server, containers_by_server, servers_by_id

    servers = (await session.execute(select(Server).where(Server.id.in_(server_ids)))).scalars().all()
    for server in servers:
        servers_by_id[server.id] = server

    for server_id in server_ids:
        server = servers_by_id.get(server_id)
        if server is None:
            continue
        try:
            if is_local_server(server):
                compose_projects_by_server[server_id] = await run_in_threadpool(list_compose_projects)
                containers_by_server[server_id] = await run_in_threadpool(list_containers, True)
            else:
                target = None
                try:
                    target = await docker_target.make_target(session, server)
                    with docker_target.use_target(target):
                        compose_projects_by_server[server_id] = await run_in_threadpool(list_compose_projects)
                        containers_by_server[server_id] = await run_in_threadpool(list_containers, True)
                finally:
                    if target is not None:
                        await run_in_threadpool(target.close)
        except Exception:
            compose_projects_by_server[server_id] = []
            containers_by_server[server_id] = []

    return compose_projects_by_server, containers_by_server, servers_by_id


async def _annotate_rules_with_matches(
    session: AsyncSession,
    raw_rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized = [normalize_zoraxy_rule(raw) for raw in raw_rules]
    instances = (await session.execute(select(AppInstance).order_by(AppInstance.id.asc()))).scalars().all()
    if not instances or not normalized:
        return normalized
    compose_map, container_map, server_map = await _collect_runtime_inventory(session, instances)
    matches = match_rules_to_instances(
        normalized,
        instances,
        compose_projects_by_server=compose_map,
        containers_by_server=container_map,
        servers_by_id=server_map,
    )
    for item in normalized:
        hit = matches.get(item["domain"].lower())
        if hit is not None:
            instance, _reason = hit
            item["matched_instance_id"] = instance.id
            item["matched_instance_name"] = instance.name
    return normalized


async def list_zoraxy_rules(
    session: AsyncSession,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    record = await require_zoraxy_connection(session)
    password = _decrypt_connection_password(record)
    try:
        async with ZoraxyClient(
            base_url=record.base_url,
            username=record.username,
            password=password,
            verify_tls=record.verify_tls,
            transport=transport,
        ) as client:
            raw_rules = await client.list_raw_rules()
            global_tls = await client.check_global_tls()
    except ZoraxyError as exc:
        record.status = "error"
        record.last_error = sanitize_error_message(exc.message, secrets_to_redact=[password])
        session.add(record)
        await session.flush()
        raise _http_exception_from_zoraxy(exc, secrets_to_redact=[password]) from exc

    now = utcnow()
    record.status = "connected"
    record.last_error = None
    record.last_synced_at = now
    session.add(record)
    await session.flush()

    rules = await _annotate_rules_with_matches(session, raw_rules)
    return {
        "rules": rules,
        "global_tls": global_tls,
        "synced_at": now,
    }


async def create_zoraxy_rule(
    session: AsyncSession,
    *,
    domain: str,
    upstream: str,
    require_tls: bool = False,
    skip_cert_validation: bool = False,
    bypass_global_tls: bool = False,
    websocket_enabled: bool = True,
    skip_ws_origin_check: bool = True,
    tags: list[str] | None = None,
    app_instance_id: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    try:
        normalized_domain = normalize_domain(domain)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    normalized_upstream = upstream.strip()
    if not normalized_upstream:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上游目标地址不能为空")

    instance: AppInstance | None = None
    if app_instance_id is not None:
        instance = await session.get(AppInstance, app_instance_id)
        if instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")

    record = await require_zoraxy_connection(session)
    password = _decrypt_connection_password(record)
    try:
        async with ZoraxyClient(
            base_url=record.base_url,
            username=record.username,
            password=password,
            verify_tls=record.verify_tls,
            transport=transport,
        ) as client:
            existing = await client.get_raw_rule(normalized_domain)
            if existing is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"代理规则 {normalized_domain} 已存在")
            await client.add_rule(
                domain=normalized_domain,
                upstream=normalized_upstream,
                require_tls=require_tls,
                skip_cert_validation=skip_cert_validation,
                bypass_global_tls=bypass_global_tls,
                websocket_enabled=websocket_enabled,
                skip_ws_origin_check=skip_ws_origin_check,
                tags=tags or [],
            )
            raw_rules = await client.list_raw_rules()
            global_tls = await client.check_global_tls()
    except ZoraxyError as exc:
        raise _http_exception_from_zoraxy(exc, secrets_to_redact=[password]) from exc

    annotated = await _annotate_rules_with_matches(session, raw_rules)
    created_rule = next((item for item in annotated if item["domain"].lower() == normalized_domain), None)
    if created_rule is None:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Zoraxy 创建规则后未查询到目标规则")

    if instance is not None:
        instance.access_url = build_access_url(
            normalized_domain,
            bypass_global_tls=created_rule["bypass_global_tls"],
            global_tls=global_tls,
            public_scheme=record.public_scheme,
        )
        session.add(instance)
        await session.flush()
        created_rule["matched_instance_id"] = instance.id
        created_rule["matched_instance_name"] = instance.name

    return created_rule


async def update_zoraxy_rule(
    session: AsyncSession,
    domain: str,
    *,
    new_domain: str | None = None,
    upstream: str | None = None,
    enabled: bool | None = None,
    require_tls: bool | None = None,
    skip_cert_validation: bool | None = None,
    bypass_global_tls: bool | None = None,
    websocket_enabled: bool | None = None,
    skip_ws_origin_check: bool | None = None,
    tags: list[str] | None = None,
    app_instance_id: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    try:
        current_domain = normalize_domain(domain)
        target_domain = normalize_domain(new_domain) if new_domain is not None and new_domain.strip() else current_domain
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    instance: AppInstance | None = None
    if app_instance_id is not None:
        instance = await session.get(AppInstance, app_instance_id)
        if instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")

    record = await require_zoraxy_connection(session)
    password = _decrypt_connection_password(record)
    try:
        async with ZoraxyClient(
            base_url=record.base_url,
            username=record.username,
            password=password,
            verify_tls=record.verify_tls,
            transport=transport,
        ) as client:
            raw_rule = await client.get_raw_rule(current_domain)
            if raw_rule is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"代理规则 {current_domain} 不存在")

            effective_domain = current_domain
            if target_domain != current_domain:
                await client.set_hostname(current_domain, target_domain)
                effective_domain = target_domain

            upstream_fields_changed = any(
                value is not None
                for value in (upstream, require_tls, skip_cert_validation, skip_ws_origin_check)
            )
            if upstream_fields_changed:
                upstream_info = await client.list_upstreams(effective_domain)
                active_origins = [item for item in (upstream_info.get("ActiveOrigins") or []) if isinstance(item, dict)]
                inactive_origins = [item for item in (upstream_info.get("InactiveOrigins") or []) if isinstance(item, dict)]
                if active_origins:
                    primary_raw = active_origins[0]
                    is_active = True
                elif inactive_origins:
                    primary_raw = inactive_origins[0]
                    is_active = False
                else:
                    primary_raw = None
                    is_active = True

                if primary_raw is not None:
                    old_origin = str(primary_raw.get("OriginIpOrDomain") or "")
                    next_origin = upstream.strip() if upstream is not None else old_origin
                    if not next_origin:
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上游目标地址不能为空")
                    payload_dict = {
                        **primary_raw,
                        "OriginIpOrDomain": next_origin,
                        "RequireTLS": require_tls if require_tls is not None else bool(primary_raw.get("RequireTLS", False)),
                        "SkipCertValidations": (
                            skip_cert_validation
                            if skip_cert_validation is not None
                            else bool(primary_raw.get("SkipCertValidations", False))
                        ),
                        "SkipWebSocketOriginCheck": (
                            skip_ws_origin_check
                            if skip_ws_origin_check is not None
                            else bool(primary_raw.get("SkipWebSocketOriginCheck", False))
                        ),
                    }
                    await client.update_upstream(
                        domain=effective_domain,
                        old_origin=old_origin,
                        payload_dict=payload_dict,
                        active=is_active,
                    )
                else:
                    next_origin = (upstream or "").strip()
                    if not next_origin:
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少上游目标地址")
                    await client.add_upstream(
                        domain=effective_domain,
                        origin=next_origin,
                        require_tls=bool(require_tls) if require_tls is not None else False,
                        skip_cert_validation=bool(skip_cert_validation) if skip_cert_validation is not None else False,
                        skip_ws_origin_check=True if skip_ws_origin_check is None else bool(skip_ws_origin_check),
                        active=True,
                    )

            if any(value is not None for value in (bypass_global_tls, websocket_enabled, tags)):
                await client.edit_rule(
                    raw_rule,
                    domain=effective_domain,
                    bypass_global_tls=bypass_global_tls,
                    websocket_enabled=websocket_enabled,
                    tags=tags,
                )

            current_enabled = not bool(raw_rule.get("Disabled", False))
            if enabled is not None and enabled != current_enabled:
                await client.toggle_rule(effective_domain, enabled)

            raw_rules = await client.list_raw_rules()
            global_tls = await client.check_global_tls()
    except ZoraxyError as exc:
        raise _http_exception_from_zoraxy(exc, secrets_to_redact=[password]) from exc

    annotated = await _annotate_rules_with_matches(session, raw_rules)
    updated_rule = next((item for item in annotated if item["domain"].lower() == effective_domain), None)
    if updated_rule is None:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Zoraxy 更新规则后未查询到目标规则")

    if instance is not None:
        instance.access_url = build_access_url(
            effective_domain,
            bypass_global_tls=updated_rule["bypass_global_tls"],
            global_tls=global_tls,
            public_scheme=record.public_scheme,
        )
        session.add(instance)
        await session.flush()
        updated_rule["matched_instance_id"] = instance.id
        updated_rule["matched_instance_name"] = instance.name

    return updated_rule


async def toggle_zoraxy_rule(
    session: AsyncSession,
    domain: str,
    *,
    enabled: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    try:
        normalized_domain = normalize_domain(domain)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    record = await require_zoraxy_connection(session)
    password = _decrypt_connection_password(record)
    try:
        async with ZoraxyClient(
            base_url=record.base_url,
            username=record.username,
            password=password,
            verify_tls=record.verify_tls,
            transport=transport,
        ) as client:
            raw_rule = await client.get_raw_rule(normalized_domain)
            if raw_rule is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"代理规则 {normalized_domain} 不存在")
            await client.toggle_rule(normalized_domain, enabled)
            raw_rules = await client.list_raw_rules()
    except ZoraxyError as exc:
        raise _http_exception_from_zoraxy(exc, secrets_to_redact=[password]) from exc

    annotated = await _annotate_rules_with_matches(session, raw_rules)
    updated = next((item for item in annotated if item["domain"].lower() == normalized_domain), None)
    if updated is None:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Zoraxy 切换状态后未查询到目标规则")
    return updated


async def delete_zoraxy_rule(
    session: AsyncSession,
    domain: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    try:
        normalized_domain = normalize_domain(domain)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    record = await require_zoraxy_connection(session)
    password = _decrypt_connection_password(record)
    try:
        async with ZoraxyClient(
            base_url=record.base_url,
            username=record.username,
            password=password,
            verify_tls=record.verify_tls,
            transport=transport,
        ) as client:
            raw_rule = await client.get_raw_rule(normalized_domain)
            if raw_rule is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"代理规则 {normalized_domain} 不存在")
            await client.delete_rule(normalized_domain)
    except ZoraxyError as exc:
        raise _http_exception_from_zoraxy(exc, secrets_to_redact=[password]) from exc

    return {"domain": normalized_domain, "deleted": True}


def _derive_host_network_lan_url(
    rule: dict[str, Any],
    instance: AppInstance,
    *,
    has_published_ports: bool,
) -> str | None:
    if has_published_ports:
        return instance.url
    origin_host, origin_port = _parse_origin_host_port(str(rule.get("upstream") or ""))
    if origin_port and _is_ip_literal(origin_host):
        return f"http://{origin_host}:{origin_port}"
    return instance.url


async def sync_app_domains(
    session: AsyncSession,
    *,
    server_id: int | None = None,
    apply_mappings: bool = False,
    overwrite: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    record = await require_zoraxy_connection(session)
    password = _decrypt_connection_password(record)
    try:
        async with ZoraxyClient(
            base_url=record.base_url,
            username=record.username,
            password=password,
            verify_tls=record.verify_tls,
            transport=transport,
        ) as client:
            raw_rules = await client.list_raw_rules()
            global_tls = await client.check_global_tls()
    except ZoraxyError as exc:
        record.status = "error"
        record.last_error = sanitize_error_message(exc.message, secrets_to_redact=[password])
        session.add(record)
        await session.flush()
        raise _http_exception_from_zoraxy(exc, secrets_to_redact=[password]) from exc

    now = utcnow()
    record.status = "connected"
    record.last_error = None
    record.last_synced_at = now
    session.add(record)

    rules = [normalize_zoraxy_rule(raw) for raw in raw_rules]
    stmt = select(AppInstance).order_by(AppInstance.id.asc())
    if server_id is not None:
        stmt = stmt.where(AppInstance.server_id == server_id)
    instances = (await session.execute(stmt)).scalars().all()

    compose_map, container_map, server_map = await _collect_runtime_inventory(session, instances)
    matches = match_rules_to_instances(
        rules,
        instances,
        compose_projects_by_server=compose_map,
        containers_by_server=container_map,
        servers_by_id=server_map,
    )

    rules_by_domain = {item["domain"].lower(): item for item in rules if item.get("domain")}
    mappings: list[dict[str, Any]] = []
    updated_count = 0

    for domain_key, (instance, matched_by) in matches.items():
        rule = rules_by_domain[domain_key]
        access_url = build_access_url(
            rule["domain"],
            bypass_global_tls=rule["bypass_global_tls"],
            global_tls=global_tls,
            public_scheme=record.public_scheme,
        )
        ctx = _instance_runtime_context(
            instance,
            compose_projects_by_server=compose_map,
            containers_by_server=container_map,
            servers_by_id=server_map,
        )
        has_published_ports = bool(ctx["published_ports"])
        derived_lan_url = _derive_host_network_lan_url(
            rule,
            instance,
            has_published_ports=has_published_ports,
        )

        applied = False
        if apply_mappings:
            changed = False
            if overwrite or not instance.access_url:
                if instance.access_url != access_url:
                    instance.access_url = access_url
                    changed = True
            if derived_lan_url and not has_published_ports and (overwrite or not instance.url):
                if instance.url != derived_lan_url:
                    instance.url = derived_lan_url
                    changed = True
            if changed:
                session.add(instance)
                updated_count += 1
                applied = True

        mappings.append(
            {
                "instance_id": instance.id,
                "instance_name": instance.name,
                "domain": rule["domain"],
                "access_url": access_url,
                "lan_url": derived_lan_url,
                "matched_by": matched_by,
                "applied": applied,
            }
        )

    await session.flush()
    mappings.sort(key=lambda item: item["instance_id"])
    return {
        "total_rules": len(rules),
        "matched_count": len(mappings),
        "updated_count": updated_count,
        "mappings": mappings,
    }
