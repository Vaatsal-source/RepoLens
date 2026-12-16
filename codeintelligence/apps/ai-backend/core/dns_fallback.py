"""
Resolve hostnames through public DNS (Google/Cloudflare) when the system resolver fails.

Some home/ISP routers refuse to resolve cloud database hostnames (e.g. *.neon.tech). This
module only kicks in after the normal lookup has failed, so it is a no-op on healthy networks.
"""
import os
import socket
from functools import lru_cache

import dns.resolver

_PUBLIC_DNS = ["8.8.8.8", "1.1.1.1"]
_original_getaddrinfo = socket.getaddrinfo


@lru_cache(maxsize=256)
def resolve_ipv4(host: str):
    """Return an IPv4 address for host via public DNS, or None."""
    resolver = dns.resolver.Resolver(configure=False)
    resolver.nameservers = _PUBLIC_DNS
    resolver.lifetime = 5
    try:
        return str(resolver.resolve(host, "A")[0])
    except Exception:
        return None


def system_can_resolve(host: str) -> bool:
    try:
        _original_getaddrinfo(host, None)
        return True
    except socket.gaierror:
        return False


def _getaddrinfo(host, *args, **kwargs):
    try:
        return _original_getaddrinfo(host, *args, **kwargs)
    except socket.gaierror:
        if isinstance(host, str) and host not in ("localhost",) and not host.replace(".", "").isdigit():
            ip = resolve_ipv4(host)
            if ip:
                print(f"[dns_fallback] system DNS failed for {host}; using public DNS ({ip})")
                return _original_getaddrinfo(ip, *args, **kwargs)
        raise


def install():
    # Some Windows trust stores lack newer roots (e.g. SSL.com, used by Neo4j Aura). Use certifi's bundle.
    try:
        import certifi

        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    except ImportError:
        pass
    socket.getaddrinfo = _getaddrinfo
