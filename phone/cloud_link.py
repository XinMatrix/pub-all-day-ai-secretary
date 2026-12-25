"""HTTPS requests to the configured model provider. No retries after sending a request."""
import asyncio
import fnmatch
import socket
import sys
import urllib.request
from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import urlsplit

import aiohttp


def bypass(host):
    # The Windows urllib helper performs forward and reverse DNS even for a
    # hostname rule. A loopback proxy must still work while DNS is unavailable.
    if urllib.request.proxy_bypass_environment(host):
        return True
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                rules = str(winreg.QueryValueEx(key, "ProxyOverride")[0])
        except OSError:
            return False
        return any(fnmatch.fnmatchcase(host, rule.strip().lower()) for rule in rules.split(";"))
    return False


def local_proxy():
    """Only use a credential-free HTTP CONNECT proxy on loopback, if configured."""
    try:
        value = urllib.request.getproxies().get("https", "")
        p = urlsplit(value)
        if (p.scheme == "http" and p.hostname in ("127.0.0.1", "::1", "localhost")
                and not p.username and not p.password and p.port and p.path in ("", "/")
                and not p.query and not p.fragment and not bypass("api.deepseek.com")):
            return value
    except (OSError, ValueError):
        pass
    return None


@asynccontextmanager
async def post(client, url, headers, fields):
    """Recreate multipart data only on a connection failure before the HTTP body."""
    proxy = await asyncio.to_thread(local_proxy)
    async with AsyncExitStack() as stack:
        for attempt in range(2):
            try:
                options = {}
                # A stalled local proxy must not consume the whole voice turn.
                # Only switch routes before TLS connects, never after sending audio.
                if url.endswith("/tools/asr") and isinstance(getattr(client, "timeout", None), aiohttp.ClientTimeout):
                    limit = 2.5 if proxy and not attempt else 8 if attempt else 5
                    options["timeout"] = aiohttp.ClientTimeout(total=client.timeout.total,
                        connect=limit, sock_connect=limit, sock_read=client.timeout.sock_read)
                request = client.post(url, headers=headers, allow_redirects=False,
                                      **({"proxy": proxy} if proxy else {}), **options, **fields())
                response = await stack.enter_async_context(request)
                break
            except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
                raise
            except (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError):
                if attempt:
                    raise
                # A local VPN may have come up or gone away while the phone was listening.
                proxy = None if proxy else await asyncio.to_thread(local_proxy)
                await asyncio.sleep(.25)
        response.raise_for_status()
        yield response


def failure(error, phase):
    if isinstance(error, aiohttp.ClientSSLError):
        return "无法验证语音服务的安全连接，请检查电脑时间和网络。"
    if isinstance(error, aiohttp.ClientConnectorError):
        return "电脑连不上语音服务，请检查电脑网络后再试。"
    if isinstance(error, asyncio.TimeoutError):
        return "语音服务响应超时，请再说一次。"
    status = getattr(error, "status", None)
    if status in (401, 403):
        return "服务授权失败，请检查电脑上的接口配置。"
    if status == 402:
        return "服务余额不足，请检查账户。"
    if status == 429:
        return "服务繁忙，请稍后再试。"
    return phase + "未完成，请再试一次。"


def diagnostic(error):
    cause = getattr(error, "os_error", None)
    detail = getattr(error, "status", None) or type(error).__name__
    if isinstance(cause, socket.gaierror):
        return "DNS"
    code = getattr(cause, "winerror", None) or getattr(cause, "errno", None)
    return f"{detail} ({code})" if code else str(detail)
