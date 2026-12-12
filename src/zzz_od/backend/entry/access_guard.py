"""后端服务的访问守卫：在 ASGI 最外层对 MCP ``/mcp`` 与 HTTP 端点统一把关。

服务监听本机端口时，浏览器里任意网页都能向 ``http://127.0.0.1:<端口>`` 发请求
（跨站请求不需要读到响应就能触发「启动游戏 / 跑自动化」这类有副作用的端点），
本机其他程序也能直接调用。守卫按两层规则放行：

- **来源校验**（监听本机回环地址时启用）：``Host`` 必须指向本机，``Origin`` 存在时
  也必须是本机页面；挡住网页跨站请求与 DNS 重绑定。规则与 MCP SDK 对 ``/mcp``
  的内置保护一致，这里把同一口径覆盖到 ``custom_route`` 挂的全部端点。
- **令牌校验**（配置了访问令牌时启用）：除服务探测端点外，请求必须带
  ``Authorization: Bearer <令牌>``；挡住不知道令牌的本机程序。浏览器跨站请求
  无法在不经预检的情况下带上该标头，预检本身也会被拒绝。

本模块只依赖标准库与框架日志，GUI 等调用方可以直接导入其中的令牌读取与标头构造函数。
"""

import hmac
import json
import os
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any

from one_dragon.utils.log_utils import log

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# 访问令牌所在的环境变量名；值为空或未设置时不启用令牌校验。
TOKEN_ENV_NAME: str = 'OD_BACKEND_TOKEN'

# ``--host`` 取这些值时视为只监听本机回环，可以按本机口径校验 Host / Origin。
LOOPBACK_BIND_HOSTS: frozenset[str] = frozenset({'127.0.0.1', 'localhost', '::1'})

# Host / Origin 标头里合法的本机主机写法（IPv6 在标头里带方括号）。
_LOOPBACK_HEADER_HOSTS: frozenset[str] = frozenset({'127.0.0.1', 'localhost', '[::1]'})

# 不要求令牌的路径：服务探测端点只返回「是不是本项目服务、是否就绪」，
# GUI 与启动脚本靠它判活，不携带任何游戏或账号信息。
_TOKEN_FREE_PATHS: frozenset[str] = frozenset({'/health'})


@dataclass(frozen=True)
class AccessPolicy:
    """访问守卫的放行规则。

    Attributes:
        check_local_origin: 是否要求 Host / Origin 指向本机回环。
        token: 访问令牌；``None`` 表示不启用令牌校验。
    """

    check_local_origin: bool
    token: str | None


# 默认规则：只做本机来源校验。不读环境变量，测试直接装配 app 时零外部依赖。
LOCAL_ONLY_POLICY: AccessPolicy = AccessPolicy(check_local_origin=True, token=None)


@dataclass(frozen=True)
class _Denial:
    """一次拒绝的 HTTP 状态码与给调用方看的原因。"""

    status: int
    reason: str


def read_token_from_env() -> str | None:
    """从环境变量读取访问令牌，未设置或为空白时返回 ``None``。"""
    token = os.environ.get(TOKEN_ENV_NAME, '').strip()
    return token or None


def build_auth_headers(token: str | None) -> dict[str, str]:
    """构造调用后端服务时要带的请求标头；没有令牌时返回空字典。"""
    if token is None:
        return {}
    return {'Authorization': f'Bearer {token}'}


def build_access_policy(host: str, token: str | None) -> AccessPolicy:
    """按监听地址与令牌得出放行规则。

    监听非本机地址时 Host 标头是外部地址、无法按本机口径校验，令牌成为唯一防线，
    因此这种情况下必须配置令牌，否则拒绝启动。

    Args:
        host: 服务监听地址（``--host``）。
        token: 访问令牌，``None`` 表示未配置。

    Returns:
        对应的 ``AccessPolicy``。

    Raises:
        ValueError: 监听非本机地址且未配置令牌。
    """
    is_loopback = host in LOOPBACK_BIND_HOSTS
    if not is_loopback and token is None:
        raise ValueError(
            f'监听非本机地址 {host} 时必须先设置环境变量 {TOKEN_ENV_NAME}（访问令牌），否则任何能连到该地址的机器都能操作游戏'
        )
    return AccessPolicy(check_local_origin=is_loopback, token=token)


def _header(scope: Scope, name: bytes) -> str | None:
    """取请求标头的值；``name`` 需为小写字节串（ASGI 规范里标头名已小写）。"""
    for key, value in scope.get('headers', []):
        if key == name:
            return value.decode('latin-1')
    return None


def _is_loopback_authority(authority: str) -> bool:
    """判断 ``主机[:端口]`` 是否指向本机回环。

    按完整主机名比对而不是前缀比对，``127.0.0.1.evil.example`` 这类写法不放行。
    """
    value = authority.lower()
    host, sep, port = value.rpartition(':')
    if not sep or ']' in port:
        # 没有端口；第二个条件对应冒号属于 IPv6 字面量内部的情况（如 ``[::1]``）。
        host, port = value, ''
    if port and not port.isdigit():
        return False
    return host in _LOOPBACK_HEADER_HOSTS


def _is_loopback_origin(origin: str) -> bool:
    """判断 Origin 是否是本机页面（``http://本机主机[:端口]``）。"""
    scheme, sep, authority = origin.partition('://')
    return sep != '' and scheme.lower() == 'http' and _is_loopback_authority(authority)


def _bearer_matches(authorization: str | None, token: str) -> bool:
    """判断 Authorization 标头是否携带了正确的 Bearer 令牌（定长时间比较）。"""
    if authorization is None:
        return False
    scheme, _, credential = authorization.partition(' ')
    if scheme.lower() != 'bearer':
        return False
    return hmac.compare_digest(credential.strip().encode('latin-1'), token.encode('utf-8'))


class AccessGuardMiddleware:
    """按 ``AccessPolicy`` 放行或拒绝请求的纯 ASGI 中间件。

    写成纯 ASGI 而不是 Starlette 的 ``BaseHTTPMiddleware``：后者会包一层响应流，
    MCP 的流式响应不能被缓冲或改写；这里只在放行前看请求标头，不触碰响应。
    """

    def __init__(self, app: ASGIApp, policy: AccessPolicy) -> None:
        self.app: ASGIApp = app
        self.policy: AccessPolicy = policy

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # lifespan 等非请求事件必须原样透传，MCP 会话管理器靠它启动与收尾。
        if scope['type'] not in ('http', 'websocket'):
            await self.app(scope, receive, send)
            return

        denial = self._check(scope)
        if denial is None:
            await self.app(scope, receive, send)
            return

        log.warning(f"后端访问守卫拒绝请求: {scope.get('method', scope['type'])} {scope.get('path')} -> {denial.status} {denial.reason}")
        await _send_denial(scope, send, denial)

    def _check(self, scope: Scope) -> _Denial | None:
        """按规则检查一个请求，放行返回 ``None``，否则返回拒绝信息。"""
        if self.policy.check_local_origin:
            host = _header(scope, b'host')
            if host is None or not _is_loopback_authority(host):
                return _Denial(421, '请求的 Host 不是本机地址，已拒绝')
            origin = _header(scope, b'origin')
            if origin is not None:
                if not _is_loopback_origin(origin):
                    return _Denial(403, '请求来自非本机页面，已拒绝')
            elif _header(scope, b'sec-fetch-site') == 'cross-site':
                # 浏览器发图片、脚本这类不带 Origin 的跨站 GET 时，仍会用这个标头标明跨站。
                return _Denial(403, '请求来自非本机页面，已拒绝')

        token = self.policy.token
        if (
            token is not None
            and scope.get('path') not in _TOKEN_FREE_PATHS
            and not _bearer_matches(_header(scope, b'authorization'), token)
        ):
            return _Denial(401, f'缺少或错误的访问令牌：请求需带标头 Authorization: Bearer <环境变量 {TOKEN_ENV_NAME} 的值>')
        return None


async def _send_denial(scope: Scope, send: Send, denial: _Denial) -> None:
    """向调用方发出拒绝响应（HTTP 为 ``{"error": 原因}`` JSON，WebSocket 为策略违规关闭）。"""
    if scope['type'] == 'websocket':
        await send({'type': 'websocket.close', 'code': 1008})
        return

    body = json.dumps({'error': denial.reason}, ensure_ascii=False).encode('utf-8')
    headers: list[tuple[bytes, bytes]] = [
        (b'content-type', b'application/json; charset=utf-8'),
        (b'content-length', str(len(body)).encode('ascii')),
    ]
    if denial.status == 401:
        headers.append((b'www-authenticate', b'Bearer'))
    await send({'type': 'http.response.start', 'status': denial.status, 'headers': headers})
    await send({'type': 'http.response.body', 'body': body})
