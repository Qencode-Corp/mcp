"""SSRF defence for source URLs accepted by the MCP tools.

The boundary this module guards: an attacker-supplied URL in
``transcode_video.source`` or ``start_encode2_raw.query.source``
flowing onward to the upstream Qencode API. See
``docs/security/THREAT_MODEL.md`` §2 (T2 / MCP05) and §3 (boundary
B3) for the threat context.

Defence goals (in priority order):

1. **Don't help an attacker reach RS-adjacent services** through
   obvious literal URLs — loopback (``127.0.0.1``, ``::1``),
   metadata endpoints (AWS IMDS ``169.254.169.254``,
   ``metadata.google.internal``), private RFC1918 / RFC4193 ranges.
2. **Reject exotic schemes** (``file://``, ``gopher://``,
   ``javascript:``, ``data:``, ``dict://``) that have been the source
   of SSRF gadgets in HTTP fetchers historically. The connector
   wouldn't pass them to Qencode anyway, but failing fast at the
   tool boundary gives the agent a clear actionable error instead
   of waiting for an opaque upstream timeout.
3. **Catch numeric-encoding bypasses** for IPv4 (``2130706433``,
   ``0x7f000001``) that ``ipaddress.ip_address`` doesn't recognise
   but most HTTP clients happily resolve to a real address.

Out of scope (documented limitations):

* **No DNS resolution.** A public hostname that resolves to a private
  IP (classic DNS rebinding) is *not* caught here. Reasons:
  (a) DNS would introduce a network round-trip on every tool call;
  (b) it would break ``NO_NETWORK=1`` tests; (c) Qencode is a public
  ingress that does its own fetcher-side SSRF checks. Adding DNS
  validation here would be defence-in-depth, but it's deferred to
  Phase 3 step 5 ("DoS resilience") or later.
* **No port-level filtering.** Whether port 22 / 23 / 11211 should
  be blocked is a debate we punt to Qencode.
* **No octal IPv4 parsing.** ``http://017700000001/`` (octal
  127.0.0.1) is not normalised — Python 3 rejects ``int("017", 0)``
  for that exact reason, and the attack class is rare enough in
  modern tooling that the false-positive risk of a regex-based
  parser outweighs the catch.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

_IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# Names the URL in a refusal, so the agent sees which argument was rejected.
SOURCE_URL_LABEL = "source URL"
RESULT_URL_LABEL = "result URL"

# Schemes that may legitimately appear as source URLs.
# - http / https get hostname-level checks below.
# - s3 / tus pass through (validated by upstream / portal flows).
# Anything else is rejected outright (see ``_BANNED_SCHEMES`` in the
# error message construction).
_ALLOWED_SCHEMES = frozenset({"http", "https", "s3", "tus"})

# CIDR blocks we ban *in addition to* the heuristics on
# ``IPAddress`` (``is_private`` / ``is_loopback`` / …). The standard
# library's classification depends on Python version: 100.64.0.0/10
# (RFC 6598 carrier-grade NAT) was only added to ``_private_networks``
# in CPython 3.12, so we list it explicitly to cover 3.10 / 3.11
# (the project's lower bound is 3.10 per pyproject).
#
# Any future "this CIDR should also be blocked even though
# ``is_private`` doesn't know about it" goes here, with a one-line
# reason. The list intentionally stays small — the IP-class
# heuristics already cover ~95 % of the threat shapes; this is the
# patch list for the remaining 5 %.
_EXTRA_BANNED_V4_NETWORKS = (
    ipaddress.IPv4Network("100.64.0.0/10"),  # RFC 6598 CGNAT — missing on Py<3.12
)
_EXTRA_BANNED_V6_NETWORKS: tuple[ipaddress.IPv6Network, ...] = ()

# Hostnames that always denote an RS-adjacent target regardless of
# what they resolve to. We block them by string match so that a
# tampered ``/etc/hosts`` on the server can't widen the attack
# surface.
_BANNED_HOSTNAMES = frozenset(
    {
        "localhost",
        "ip6-localhost",
        "ip6-loopback",
        "0.0.0.0",  # noqa: S104 — defensively listed; not a bind address.
        # Cloud metadata endpoints — same threat shape across providers.
        "metadata.google.internal",
        "metadata",
        "instance-data",
        "metadata.azure.com",
        "metadata.azure.internal",
    }
)


def assert_safe_status_url(url: str) -> None:
    """Raise ``ValueError`` if a job ``status_url`` looks like an SSRF vector.

    Defence-in-depth for ``get_job_status_detailed``: the ``status_url``
    is supplied by the upstream Qencode API (trusted), but the connector
    POSTs to it verbatim, so we re-run the same loopback / private-range /
    metadata-endpoint host checks used for source URLs before following it.
    Unlike ``assert_safe_source_url`` this requires ``https`` specifically —
    a job master node is never reached over ``http`` / ``s3`` / ``tus`` —
    and never resolves DNS (same offline guarantee).
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("status URL is empty.")

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise ValueError(f"status URL is malformed: {exc}.") from None

    if parsed.scheme.lower() != "https":
        raise ValueError(
            f"status URL scheme must be https (got {parsed.scheme!r})."
        )

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"status URL has no host: {url!r}.")

    if host in _BANNED_HOSTNAMES:
        raise ValueError(
            f"status URL host {host!r} resolves to an RS-adjacent service "
            f"(loopback / cloud metadata endpoint); refusing to follow."
        )

    ip = _try_parse_ip(host)
    if ip is not None:
        _assert_routable_ip(ip, host=host)


def assert_safe_result_url(url: str) -> None:
    """Raise ``ValueError`` if a job result-file URL is unsafe to fetch.

    Used by ``fetch_job_result`` (QCD-4560), which reads a completed job's
    result file server-side and returns it inline — the workaround for
    clients (notably Claude Desktop) whose built-in web fetch is blocked by
    the temp-storage bucket's ``robots.txt`` 403 + Cloudflare bot challenge.

    The URL originates from a job status (``texts[].url`` + ``storage.names``,
    or ``videos[]`` / ``images[]`` / ``audios[]``), but the agent passes it
    back in as a plain argument, so we re-run the full SSRF boundary before
    the RS makes the GET. Requires ``https`` specifically — result files are
    served over https (temp storage) or live behind an s3:// URL that is not
    directly fetchable (handled at the tool layer). Same offline guarantee as
    the other guards: no DNS, no socket. Unlike
    ``assert_safe_storage_endpoint`` this does NOT restrict the host to
    ``*.qencode.com`` — a user may route a job ``destination`` to their own
    https bucket (AWS / R2 / …), and reading that back is legitimate.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("result URL is empty.")

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise ValueError(f"result URL is malformed: {exc}.") from None

    if parsed.scheme.lower() != "https":
        raise ValueError(
            f"result URL scheme must be https (got {parsed.scheme!r})."
        )

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"result URL has no host: {url!r}.")

    if host in _BANNED_HOSTNAMES:
        raise ValueError(
            f"result URL host {host!r} resolves to an RS-adjacent service "
            f"(loopback / cloud metadata endpoint); refusing to fetch."
        )

    ip = _try_parse_ip(host)
    if ip is not None:
        _assert_routable_ip(ip, host=host, label=RESULT_URL_LABEL)


# Suffix an S3/CDN endpoint URL returned by the portal must end with before the
# RS will stream bytes to it. The presigned PUT/GET target is portal-controlled
# (trusted), so this is defense-in-depth: it stops a compromised/misconfigured
# portal from steering the RS at a loopback / private / non-Qencode host. Covers
# ``<region>.s3.qencode.com`` (prod), ``…s3-qa…`` / ``…s3-stage…``, and the
# ``…media-storage….qencode.com`` public-CDN form (contract §6).
_STORAGE_ENDPOINT_SUFFIX = ".qencode.com"


def assert_safe_storage_endpoint(url: str) -> None:
    """Raise ``ValueError`` if a portal-provided presigned URL is unsafe to call.

    Requires ``https`` and a ``*.qencode.com`` host that is not a literal
    non-routable IP. Used by ``download_url_to_bucket`` before it PUTs bytes to
    the presigned upload URL — the source URL keeps its own
    ``assert_safe_source_url`` check.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("storage endpoint URL is empty.")

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise ValueError(f"storage endpoint URL is malformed: {exc}.") from None

    if parsed.scheme.lower() != "https":
        raise ValueError(
            f"storage endpoint URL scheme must be https (got {parsed.scheme!r})."
        )

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"storage endpoint URL has no host: {url!r}.")

    ip = _try_parse_ip(host)
    if ip is not None:
        _assert_routable_ip(ip, host=host)

    if host != "qencode.com" and not host.endswith(_STORAGE_ENDPOINT_SUFFIX):
        raise ValueError(
            f"storage endpoint host {host!r} is not a Qencode storage host "
            f"(expected *{_STORAGE_ENDPOINT_SUFFIX}); refusing to stream to it."
        )


def assert_safe_source_url(url: str) -> None:
    """Raise ``ValueError`` if ``url`` looks like an SSRF vector.

    Only ``http`` / ``https`` URLs get the full host check; ``s3://``
    and ``tus:`` pass through after a scheme allow-list check.
    Synchronous and offline: no DNS, no socket, no I/O.

    Why a single function rather than a class: the check is a leaf
    operation called once per tool invocation. A class with policy
    knobs would be over-engineered for what is essentially a
    boundary assertion.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("source URL is empty.")

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise ValueError(f"source URL is malformed: {exc}.") from None

    scheme = parsed.scheme.lower()
    if not scheme:
        raise ValueError(f"source URL has no scheme: {url!r}.")

    if scheme not in _ALLOWED_SCHEMES:
        raise ValueError(
            f"source URL scheme {scheme!r} is not allowed (SSRF / "
            f"exotic-fetcher defence). Use one of: "
            f"{sorted(_ALLOWED_SCHEMES)}."
        )

    if scheme in {"s3", "tus"}:
        # Upstream / portal flows own these. The connector's job ends
        # at "scheme is on the allow-list".
        return

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError(f"source URL has no host: {url!r}.")

    if host in _BANNED_HOSTNAMES:
        raise ValueError(
            f"source URL host {host!r} resolves to an RS-adjacent "
            f"service (loopback / cloud metadata endpoint); refusing "
            f"to forward to upstream."
        )

    ip = _try_parse_ip(host)
    if ip is not None:
        _assert_routable_ip(ip, host=host)


def assert_public_host(host: str) -> None:
    """Raise ``ValueError`` if ``host`` is a banned name or non-routable IP literal.

    The host-only half of ``assert_safe_source_url``, for URLs whose scheme the
    caller has already checked (``rtmp://`` / ``rtmps://`` simulcast targets).
    Offline: no DNS.
    """
    host = (host or "").strip().lower()
    if not host:
        raise ValueError("URL has no host.")
    if host in _BANNED_HOSTNAMES:
        raise ValueError(
            f"host {host!r} is an RS-adjacent service (loopback / cloud "
            f"metadata endpoint); refusing to forward to upstream."
        )
    ip = _try_parse_ip(host)
    if ip is not None:
        _assert_routable_ip(ip, host=host)


def _try_parse_ip(host: str) -> _IPAddress | None:
    """Return an IP address if ``host`` denotes one, else ``None``.

    Covers three encodings that all map to the same wire address:

    * Dotted IPv4 (``127.0.0.1``) — via ``ipaddress.ip_address``.
    * Standard IPv6 (``::1``, ``fe80::1``) — same.
    * Numeric IPv4 (decimal ``2130706433``, hex ``0x7f000001``,
      binary ``0b...``) — via ``int(host, 0)``. Browsers and many
      HTTP clients accept these; without normalisation an attacker
      could bypass the loopback / private-range check by passing
      ``http://2130706433/`` instead of ``http://127.0.0.1/``.

    Octal IPv4 (``017700000001``) is deliberately skipped — see the
    module docstring for the rationale.
    """
    candidate = host.strip("[]")

    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        pass

    try:
        n = int(candidate, 0)
    except (ValueError, OverflowError):
        return None

    if 0 <= n <= 0xFFFF_FFFF:
        return ipaddress.IPv4Address(n)
    return None


def _refusal(label: str) -> str:
    """Closing clause of an SSRF refusal: what the server declined to do."""
    if label == RESULT_URL_LABEL:
        return "the server does not fetch internal addresses"
    return "refusing to forward to upstream"


def _assert_routable_ip(ip: _IPAddress, *, host: str, label: str = SOURCE_URL_LABEL) -> None:
    """Raise ``ValueError`` if ``ip`` is in any non-routable class.

    Multiple classes can apply to one address (e.g. ``127.0.0.1`` is
    both ``is_loopback`` and ``is_private``); we surface all of them
    in the error message so the operator sees exactly which boundary
    fired.
    """
    ip = _unwrap_embedded_ipv4(ip)
    flags: list[str] = []
    if ip.is_loopback:
        flags.append("loopback")
    if ip.is_link_local:
        flags.append("link-local (incl. AWS IMDS 169.254.169.254)")
    if ip.is_private:
        flags.append("private (RFC1918 / RFC4193)")
    if ip.is_reserved:
        flags.append("reserved")
    if ip.is_multicast:
        flags.append("multicast")
    if ip.is_unspecified:
        flags.append("unspecified (0.0.0.0 / ::)")
    # Extra CIDR patches — see _EXTRA_BANNED_*_NETWORKS rationale.
    extra_networks = (
        _EXTRA_BANNED_V4_NETWORKS
        if isinstance(ip, ipaddress.IPv4Address)
        else _EXTRA_BANNED_V6_NETWORKS
    )
    for net in extra_networks:
        if ip in net:
            flags.append(f"private (extra CIDR {net})")
            break
    if flags:
        raise ValueError(
            f"{label} host {host!r} is a non-routable IP "
            f"({', '.join(flags)}); {_refusal(label)}."
        )


_NAT64_PREFIX = ipaddress.IPv6Network("64:ff9b::/96")  # RFC 6052 well-known NAT64
_6TO4_PREFIX = ipaddress.IPv6Network("2002::/16")  # RFC 3056 6to4


def _unwrap_embedded_ipv4(ip: _IPAddress) -> _IPAddress:
    """Return the IPv4 address an IPv6 address smuggles, else ``ip`` unchanged.

    ``::ffff:127.0.0.1`` (v4-mapped), ``64:ff9b::7f00:1`` (NAT64) and
    ``2002:7f00:1::`` (6to4) all reach the IPv4 host on dual-stack / translating
    networks, so they must be judged by the embedded v4 address.
    """
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip in _NAT64_PREFIX:
            return ipaddress.IPv4Address(int(ip) & 0xFFFF_FFFF)
        if ip in _6TO4_PREFIX:
            return ipaddress.IPv4Address((int(ip) >> 80) & 0xFFFF_FFFF)
    return ip


def _is_local_address(ip: _IPAddress) -> bool:
    """True if ``ip`` is assigned to one of this host's own interfaces.

    Binding succeeds only for addresses the machine owns, so this catches the
    server's own *public* IP, which is neither loopback nor private yet reaches
    local services (nginx, internal vhosts) with a trusted source address.
    """
    family = socket.AF_INET if isinstance(ip, ipaddress.IPv4Address) else socket.AF_INET6
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.bind((str(ip), 0))
    except OSError:
        return False
    return True


def _assert_not_local(ip: _IPAddress, *, host: str, label: str = SOURCE_URL_LABEL) -> None:
    if _is_local_address(_unwrap_embedded_ipv4(ip)):
        raise ValueError(
            f"{label} host {host!r} is an address of this server itself "
            f"(non-routable for fetching); {_refusal(label)}."
        )


async def resolve_public_ips(
    host: str, port: int, *, label: str = SOURCE_URL_LABEL
) -> list[str]:
    """Resolve ``host`` and return its addresses, all verified publicly routable.

    Raises ``ValueError`` if the name does not resolve or if *any* resolved
    address is non-routable (loopback, private, link-local incl. cloud
    metadata, CGNAT, multicast, reserved, ULA, v4-mapped equivalents). One bad
    record rejects the host: an attacker DNS answers with a mix of public and
    internal addresses and hopes the client picks the internal one.

    The caller must connect to the returned addresses (not re-resolve the name)
    so DNS cannot change between this check and the connection (rebinding).

    ``label`` names the URL in the error (``source URL`` / ``result URL``).
    """
    candidate = host.strip().strip("[]").lower()
    literal = _try_parse_ip(candidate)
    if literal is not None:
        _assert_routable_ip(literal, host=host, label=label)
        _assert_not_local(literal, host=host, label=label)
        return [str(literal)]

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(
            candidate, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
    except socket.gaierror:
        raise ValueError(f"host {host!r} could not be resolved.") from None

    addresses: list[str] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        addr = str(sockaddr[0]).split("%", 1)[0]  # drop IPv6 zone id
        ip = ipaddress.ip_address(addr)
        _assert_routable_ip(ip, host=f"{host} -> {addr}", label=label)
        _assert_not_local(ip, host=f"{host} -> {addr}", label=label)
        if addr not in addresses:
            addresses.append(addr)
    if not addresses:
        raise ValueError(f"host {host!r} resolved to no addresses.")
    return addresses
