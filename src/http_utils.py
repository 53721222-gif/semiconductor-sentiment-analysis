"""HTTP 工具：强制 IPv4、带重试的 GET，以及 CDN 节点故障时的 IP 直连回退。

背景：push2his.eastmoney.com 由 trafficmanager 调度到多个 CDN 节点，
其中一个节点（140.207.67.156）在本网络下会直接断开连接，而 DNS 只返回
单个 A 记录。这里先用 DoH（阿里 223.5.5.5）拿到全部 A 记录，逐个尝试，
并带 Host 头直连可用节点。仅在普通请求失败时启用，不影响正常路径。
"""
from __future__ import annotations

import os
import random
import socket
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import requests
import urllib3

from config import MAX_RETRIES, REQUEST_TIMEOUT, SLEEP_BETWEEN_REQUESTS, USER_AGENT

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# 说明：不再全局强制 IPv4。实测 pdf.dfcfw.com 的 IPv6 节点可用、部分 IPv4 节点
# 被站点风控（HTTP 567），强制 IPv4 反而会失败。requests 会按系统解析顺序尝试。

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT})

DOH_URL = "https://223.5.5.5/resolve"
_ip_cache: dict[str, list[str]] = {}

# 已知可用的 CDN 节点：push2his 的 DNS 会轮询到个别不可达节点，
# 这里优先使用验证可达的节点，同时保留 DoH 结果作为备用。
KNOWN_GOOD_IPS: dict[str, list[str]] = {
    "push2his.eastmoney.com": ["117.184.38.143"],
}
IP_FIRST_HOSTS = {"push2his.eastmoney.com"}


def resolve_ips(host: str) -> list[str]:
    """通过 DoH 解析全部 A 记录（含 CNAME 链）。失败时返回空列表。"""
    if host in _ip_cache:
        return _ip_cache[host]
    ips: list[str] = list(KNOWN_GOOD_IPS.get(host, []))
    try:
        resp = requests.get(DOH_URL, params={"name": host, "type": "A"}, timeout=10)
        for ans in resp.json().get("Answer", []):
            if ans.get("type") == 1 and ans.get("data"):
                ips.append(ans["data"])
    except Exception:  # noqa: BLE001
        ips = []
    ips = list(dict.fromkeys(ips))
    _ip_cache[host] = ips
    return ips


def _get_via_ip(parsed, params, headers, stream, timeout):
    last_exc: Exception | None = None
    for ip in resolve_ips(parsed.hostname or ""):
        netloc = f"{ip}:{parsed.port}" if parsed.port else ip
        ip_url = urlunparse(parsed._replace(netloc=netloc))
        try:
            resp = _session.get(ip_url, params=params,
                                headers={**headers, "Host": parsed.hostname},
                                stream=stream, timeout=timeout, verify=False)
            resp.raise_for_status()
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
    raise RuntimeError(f"IP fallback failed: {parsed.hostname} ({last_exc})")


def get(url: str, *, params: dict | None = None, referer: str | None = None,
        stream: bool = False, timeout: int = REQUEST_TIMEOUT,
        ip_fallback: bool = True) -> requests.Response:
    headers = {"Referer": referer} if referer else {}
    parsed = urlparse(url)

    if ip_fallback and parsed.hostname in IP_FIRST_HOSTS:
        try:
            resp = _get_via_ip(parsed, params, headers, stream, timeout)
            time.sleep(SLEEP_BETWEEN_REQUESTS)
            return resp
        except Exception:  # noqa: BLE001
            pass

    last_exc: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = _session.get(url, params=params, headers=headers, stream=stream,
                                timeout=timeout)
            resp.raise_for_status()
            time.sleep(SLEEP_BETWEEN_REQUESTS)
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(min(2 ** attempt, 8))

    if ip_fallback:
        try:
            resp = _get_via_ip(parsed, params, headers, stream, timeout)
            time.sleep(SLEEP_BETWEEN_REQUESTS)
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
    raise RuntimeError(f"GET failed: {url} ({last_exc})")


def get_json(url: str, **kwargs):
    return get(url, **kwargs).json()


def download_file(url: str, dest: Path, *, referer: str | None = None,
                  min_bytes: int = 10_000, timeout: tuple[int, int] = (10, 60),
                  max_attempts: int = 4) -> bool:
    """下载文件；已存在且大小合理则跳过。返回是否成功。

    东方财富 PDF 站点在并发较高时会返回 567/403（"附件未授权"是永久性缺失），
    因此这里校验文件头是否为 %PDF，并对非 PDF 响应做指数退避重试。
    每个线程使用独立 Session，避免共享连接池导致的偶发阻塞。
    """
    if dest.exists() and dest.stat().st_size >= min_bytes:
        return True
    tmp = dest.with_suffix(dest.suffix + ".part")
    headers = {"Referer": referer} if referer else {}
    for attempt in range(1, max_attempts + 1):
        try:
            sess = requests.Session()
            sess.headers.update({"User-Agent": USER_AGENT})
            with sess.get(url, headers=headers, stream=True, timeout=timeout) as resp:
                resp.raise_for_status()
                chunks = resp.iter_content(chunk_size=65536)
                first = next((c for c in chunks if c), b"")
                if not first.startswith(b"%PDF"):
                    body = first[:80]
                    if b"\xe6\x9c\xaa\xe6\x8e\x88\xe6\x9d\x83" in body:  # 未授权
                        return False
                    raise RuntimeError(f"non-pdf response: {body!r}")
                with open(tmp, "wb") as fh:
                    fh.write(first)
                    for chunk in chunks:
                        if chunk:
                            fh.write(chunk)
            sess.close()
            if tmp.stat().st_size < min_bytes:
                tmp.unlink(missing_ok=True)
                return False
            tmp.replace(dest)
            return True
        except Exception as exc:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            if attempt == max_attempts:
                if os.getenv("DL_DEBUG"):
                    print(f"  [download_file] {dest.name}: {exc!r}")
                return False
            time.sleep(min(2 ** attempt + random.random(), 20))
    return False
