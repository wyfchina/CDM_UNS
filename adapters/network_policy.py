"""本地/容器内连接器的 HTTP 代理隔离策略（v0.8 R7）。

对回环、本机、容器内单标签主机名默认关闭环境代理继承（trust_env=False），
避免宿主机 HTTP_PROXY/HTTPS_PROXY 把本地模拟器或 IoTDB 请求转发到不可达代理；
远端地址保持环境代理继承。连接器配置可通过 trustEnv / trust_env 显式覆盖。
"""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlparse

_PROXY_ENV_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy",
)
_LOCAL_HOSTNAMES = {
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "host.docker.internal",
    "gateway.docker.internal",
}


def is_local_target(base_url: str) -> bool:
    """判断目标 URL 是否为本机/回环/容器内地址。"""
    host = (urlparse(base_url).hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host in _LOCAL_HOSTNAMES:
        return True
    if host.endswith(".localhost") or host.endswith(".docker.internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        pass
    # Docker/K8s 单标签服务名（如 simulator、iotdb）不含点号，视为容器内地址。
    return "." not in host and ":" not in host


def resolve_trust_env(base_url: str, *, trust_env: bool | None = None, trustEnv: bool | None = None) -> bool:
    """解析 trust_env：显式配置优先，否则本机/容器内默认 False、远端默认 True。"""
    if trust_env is not None and trustEnv is not None and bool(trust_env) != bool(trustEnv):
        raise ValueError("trustEnv 与 trust_env 配置不一致")
    override = trustEnv if trustEnv is not None else (trust_env if trust_env is not None else None)
    if override is not None:
        return bool(override)
    return not is_local_target(base_url)


def has_proxy_env() -> bool:
    """环境中是否检测到代理变量。"""
    return any(bool((os.environ.get(key) or "").strip()) for key in _PROXY_ENV_KEYS)


def proxy_hint() -> str:
    return "；检测到环境代理变量，请核对 NO_PROXY 设置" if has_proxy_env() else ""