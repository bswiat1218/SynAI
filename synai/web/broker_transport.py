"""Production Core-to-Broker mutually authenticated TLS transport (Phase 13F-C).

The transport implements ``BrokerTransport`` for ``BrokerExecutionAdapter`` and reuses
the existing versioned operation endpoint ``POST /v1/tasks/{task_id}/operations``.
It connects only to one operator-configured loopback Broker endpoint, verifies the
Broker certificate against an explicitly configured CA (never the system store),
checks its IP/DNS identity and presents the configured Core client certificate.

Outcome classification is deliberately asymmetric:

* Failures proven to happen before operation bytes could leave Core raise
  ``BrokerTransportUnavailable``.  Before every operation the transport performs a
  mutually authenticated ``GET /health`` probe, so a TLS 1.3 server-side rejection
  of the Core certificate is observed before dispatch rather than after it.
* Once the operation request may have been written, every timeout, disconnection,
  truncation, oversize or malformed reply is surfaced as an uncertain outcome.  The
  transport never retries.

Constructing this transport does not enable execution: no Core route, Chat path or
application factory constructs it, and the Broker keeps its readiness refusals.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import ssl
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from synai.broker.protocol import MAX_REQUEST_BYTES, BrokerError, canonical_json
from synai.web.credentials import check_credential_file, read_credential_file
from synai.web.broker_adapter import (
    MAX_REPLY_BYTES,
    BrokerTransportInterrupted,
    BrokerTransportRejected,
    BrokerTransportUnavailable,
)

DEFAULT_BROKER_PORT = 8766
MAX_ERROR_BYTES = 64 * 1024
MAX_PROBE_BYTES = 1024
_ID = re.compile(r"[a-f0-9]{32}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_DNS_NAME = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


_PEM_BLOCK = re.compile(rb"-----BEGIN ([A-Z0-9 ]+)-----\r?\n[A-Za-z0-9+/=\r\n]+-----END \1-----\r?\n?")


def _pem_blocks(content: bytes, allowed: str) -> list[bytes]:
    """Return PEM blocks, refusing any content other than blocks of the ``allowed`` type."""
    blocks = []
    position = 0
    stripped = content.strip()
    while position < len(stripped):
        match = _PEM_BLOCK.match(stripped + b"\n", position)
        if match is None or match.group(1).decode("ascii") != allowed:
            raise ValueError(f"Credential must contain only {allowed} PEM blocks")
        blocks.append(match.group(0))
        position = match.end()
        while position < len(stripped) and stripped[position:position + 1] in b"\r\n":
            position += 1
    if not blocks:
        raise ValueError(f"Credential must contain only {allowed} PEM blocks")
    return blocks


def _verified_crl(ca_pem: bytes, crl_pem: bytes) -> str:
    """Return the CRL PEM only if every CRL is issued and signed by a configured CA."""
    from cryptography import x509

    authorities = [x509.load_pem_x509_certificate(block) for block in _pem_blocks(ca_pem, "CERTIFICATE")]
    accepted = []
    for block in _pem_blocks(crl_pem, "X509 CRL"):
        crl = x509.load_pem_x509_crl(block)
        if not any(
            crl.issuer == authority.subject and crl.is_signature_valid(authority.public_key())
            for authority in authorities
        ):
            raise ValueError("Broker CRL is not issued by the configured Broker CA")
        accepted.append(block.decode("ascii"))
    return "".join(accepted)


@dataclass(frozen=True)
class BrokerTransportConfig:
    broker_ca_file: Path
    client_cert_file: Path
    client_key_file: Path
    host: str = "127.0.0.1"
    port: int = DEFAULT_BROKER_PORT
    server_name: str | None = None
    broker_crl_file: Path | None = None
    connect_timeout: float = 3.0
    read_timeout: float = 30.0
    write_timeout: float = 10.0
    pre_dispatch_timeout: float = 5.0
    operation_timeout: float = 55.0
    keepalive_expiry: float = 2.0

    @property
    def expected_identity(self) -> str:
        return self.server_name or self.host

    def validate(self) -> None:
        try:
            address = ipaddress.ip_address(self.host)
        except ValueError as exc:
            raise ValueError("Broker endpoint must be a loopback IP literal") from exc
        if not address.is_loopback:
            raise ValueError("Broker endpoint must be a loopback IP literal")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("Broker endpoint port is invalid")
        identity = self.expected_identity
        try:
            ipaddress.ip_address(identity)
        except ValueError:
            if not isinstance(identity, str) or not _DNS_NAME.fullmatch(identity):
                raise ValueError("Broker server identity must be an IP literal or DNS name") from None
        for name in (
            "connect_timeout", "read_timeout", "write_timeout",
            "pre_dispatch_timeout", "operation_timeout", "keepalive_expiry",
        ):
            value = getattr(self, name)
            if type(value) not in {int, float} or not 0 < value <= 600:
                raise ValueError(f"Broker transport {name} is invalid")
        if self.pre_dispatch_timeout < self.connect_timeout:
            raise ValueError("Broker pre-dispatch budget must cover the connect timeout")
        check_credential_file(self.broker_ca_file, private=False)
        check_credential_file(self.client_cert_file, private=False)
        check_credential_file(self.client_key_file, private=True)
        if self.broker_crl_file is not None:
            check_credential_file(self.broker_crl_file, private=False)

    @classmethod
    def from_env(cls) -> BrokerTransportConfig:
        required = (
            "SYNAI_CORE_BROKER_TRANSPORT_CA", "SYNAI_CORE_BROKER_CLIENT_CERT",
            "SYNAI_CORE_BROKER_CLIENT_KEY",
        )
        missing = [name for name in required if not os.environ.get(name)]
        if missing:
            raise ValueError("Core Broker transport configuration is incomplete: " + ", ".join(missing))
        crl = os.environ.get("SYNAI_CORE_BROKER_TRANSPORT_CRL")
        try:
            port = int(os.environ.get("SYNAI_CORE_BROKER_ENDPOINT_PORT", str(DEFAULT_BROKER_PORT)))
        except ValueError as exc:
            raise ValueError("Broker endpoint port is invalid") from exc
        selected = cls(
            broker_ca_file=Path(os.environ["SYNAI_CORE_BROKER_TRANSPORT_CA"]),
            client_cert_file=Path(os.environ["SYNAI_CORE_BROKER_CLIENT_CERT"]),
            client_key_file=Path(os.environ["SYNAI_CORE_BROKER_CLIENT_KEY"]),
            host=os.environ.get("SYNAI_CORE_BROKER_ENDPOINT_HOST", "127.0.0.1"),
            port=port,
            server_name=os.environ.get("SYNAI_CORE_BROKER_SERVER_NAME") or None,
            broker_crl_file=Path(crl) if crl else None,
        )
        selected.validate()
        return selected


def build_client_ssl_context(config: BrokerTransportConfig) -> ssl.SSLContext:
    """Return a TLS 1.3 client context trusting only the configured Broker CA."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    context.verify_flags |= ssl.VERIFY_X509_STRICT
    context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    ca_pem = read_credential_file(config.broker_ca_file, private=False)
    _pem_blocks(ca_pem, "CERTIFICATE")
    context.load_verify_locations(cadata=ca_pem.decode("ascii"))
    anchors = context.cert_store_stats()
    if anchors["x509"] < 1:
        raise ValueError("Broker CA file contains no certificate")
    if config.broker_crl_file is not None:
        crl_pem = _verified_crl(ca_pem, read_credential_file(config.broker_crl_file, private=False))
        # ``cadata`` accepts only certificates, so the verified CRL bytes are loaded from a private
        # copy; certificates smuggled into the operator CRL file can never become trust anchors.
        with tempfile.TemporaryDirectory(prefix="synai-crl-") as directory:
            copy = Path(directory) / "broker.crl"
            descriptor = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "w", encoding="ascii") as handle:
                handle.write(crl_pem)
            context.load_verify_locations(cafile=str(copy))
        # The copy is reopened by path; a substituted file must not have added trust anchors.
        loaded = context.cert_store_stats()
        if loaded["x509"] != anchors["x509"] or loaded["x509_ca"] != anchors["x509_ca"] or loaded["crl"] < 1:
            raise ValueError("Broker CRL loading changed the configured trust anchors")
        context.verify_flags |= ssl.VERIFY_CRL_CHECK_LEAF
    # The client chain is loaded by path from owner-controlled, non-writable locations checked
    # in ``validate``; substituting it cannot add trust, only change Core's own identity.
    context.load_cert_chain(str(config.client_cert_file), str(config.client_key_file))
    return context


class _Dispatch:
    __slots__ = ("sent",)

    def __init__(self) -> None:
        self.sent = False


class MutualTLSBrokerTransport:
    """``BrokerTransport`` over mutually authenticated TLS to one fixed loopback Broker."""

    def __init__(self, config: BrokerTransportConfig) -> None:
        config.validate()
        self.config = config
        self.pre_dispatch_timeout = config.pre_dispatch_timeout
        host = config.host if ":" not in config.host else f"[{config.host}]"
        self._origin = f"https://{host}:{config.port}"
        self._extensions = (
            {} if config.server_name is None else {"sni_hostname": config.server_name}
        )
        limits = httpx.Limits(
            max_connections=1, max_keepalive_connections=1,
            keepalive_expiry=config.keepalive_expiry,
        )
        self._client = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(
                verify=build_client_ssl_context(config), http1=True, http2=False,
                limits=limits, trust_env=False, retries=0,
            ),
            timeout=httpx.Timeout(
                connect=config.connect_timeout, read=config.read_timeout,
                write=config.write_timeout, pool=config.pre_dispatch_timeout,
            ),
            follow_redirects=False,
            trust_env=False,
            headers={"accept": "application/json", "accept-encoding": "identity"},
        )
        self._lock = asyncio.Lock()
        self._inflight: set[asyncio.Task[dict[str, Any]]] = set()
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    async def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        if self._closed:
            raise BrokerTransportUnavailable("broker_transport_closed")
        path, body = self._encode(request)
        dispatch = _Dispatch()
        exchange = asyncio.ensure_future(self._exchange(path, body, dispatch))
        self._inflight.add(exchange)
        try:
            return await exchange
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            # Shutdown cancelled the exchange underneath a caller that is still waiting.
            if dispatch.sent:
                raise BrokerTransportInterrupted("broker_transport_shutdown") from None
            raise BrokerTransportUnavailable("broker_transport_closed") from None
        finally:
            self._inflight.discard(exchange)

    async def reconcile(self, request: dict[str, Any], signature: str) -> tuple[dict[str, Any], str]:
        """Send one Core-signed reconciliation request; return the reply and the Broker leaf identity.

        The identity is the SHA-256 of the DER leaf certificate observed on the exact TLS stream
        that carried the reply, so evidence can be bound to a specific Broker deployment.
        """
        if self._closed:
            raise BrokerTransportUnavailable("broker_transport_closed")
        task_id = request.get("task_id") if isinstance(request, dict) else None
        if not isinstance(task_id, str) or not _ID.fullmatch(task_id) or not isinstance(signature, str):
            raise BrokerTransportUnavailable("broker_request_invalid")
        try:
            body = canonical_json({"schema_version": 1, "request": request, "signature": signature})
        except (BrokerError, TypeError, ValueError) as exc:
            raise BrokerTransportUnavailable("broker_request_invalid") from exc
        if len(body) > MAX_REQUEST_BYTES:
            raise BrokerTransportUnavailable("broker_request_too_large")
        peer: list[str] = []
        dispatch = _Dispatch()
        exchange = asyncio.ensure_future(
            self._exchange(f"/v1/tasks/{task_id}/reconciliation", body, dispatch, peer),
        )
        self._inflight.add(exchange)
        try:
            reply = await exchange
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            if dispatch.sent:
                raise BrokerTransportInterrupted("broker_transport_shutdown") from None
            raise BrokerTransportUnavailable("broker_transport_closed") from None
        finally:
            self._inflight.discard(exchange)
        if len(peer) != 1:
            raise BrokerTransportInterrupted("broker_identity_unobserved")
        return reply, peer[0]

    async def aclose(self) -> None:
        """Refuse new requests, abort in-flight exchanges and close every connection."""
        self._closed = True
        pending = [task for task in self._inflight if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await self._client.aclose()

    async def __aenter__(self) -> MutualTLSBrokerTransport:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    # -- request phases ------------------------------------------------------------

    @staticmethod
    def _encode(request: dict[str, Any]) -> tuple[str, bytes]:
        try:
            claim = request["claim"]
            task_id = claim["task_id"]
            body = canonical_json(request)
        except (BrokerError, KeyError, TypeError) as exc:
            raise BrokerTransportUnavailable("broker_request_invalid") from exc
        if not isinstance(task_id, str) or not _ID.fullmatch(task_id) or request.get("schema_version") != 1:
            raise BrokerTransportUnavailable("broker_request_invalid")
        if len(body) > MAX_REQUEST_BYTES:
            raise BrokerTransportUnavailable("broker_request_too_large")
        return f"/v1/tasks/{task_id}/operations", body

    async def _exchange(
        self, path: str, body: bytes, dispatch: _Dispatch, peer: list[str] | None = None,
    ) -> dict[str, Any]:
        acquired = False
        try:
            try:
                async with asyncio.timeout(self.config.pre_dispatch_timeout):
                    await self._lock.acquire()
                    acquired = True
                    await self._probe()
            except TimeoutError as exc:
                code = "broker_connect_timeout" if acquired else "broker_transport_busy"
                raise BrokerTransportUnavailable(code) from exc
            if self._closed:
                raise BrokerTransportUnavailable("broker_transport_closed")
            dispatch.sent = True
            async with asyncio.timeout(self.config.operation_timeout):
                return await self._post(path, body, peer)
        finally:
            if acquired:
                self._lock.release()

    async def _probe(self) -> None:
        """Prove a mutually authenticated connection exists before operation bytes are sent."""
        try:
            async with self._client.stream(
                "GET", f"{self._origin}/health", extensions=self._extensions,
            ) as response:
                content = await _bounded_body(response, MAX_PROBE_BYTES)
        except httpx.TimeoutException as exc:
            raise BrokerTransportUnavailable("broker_connect_timeout") from exc
        except (httpx.HTTPError, _Oversized, _Truncated, ssl.SSLError, OSError) as exc:
            raise BrokerTransportUnavailable("broker_unreachable") from exc
        try:
            alive = response.status_code == 200 and _strict_json(content) == {"status": "alive"}
        except BrokerTransportInterrupted:
            alive = False
        if not alive:
            raise BrokerTransportUnavailable("broker_probe_invalid")

    async def _post(self, path: str, body: bytes, peer: list[str] | None = None) -> dict[str, Any]:
        headers_received = False
        try:
            async with self._client.stream(
                "POST", f"{self._origin}{path}", content=body,
                headers={"content-type": "application/json"}, extensions=self._extensions,
            ) as response:
                headers_received = True
                if peer is not None:
                    identity = _peer_identity(response)
                    if identity is not None:
                        peer.append(identity)
                if response.status_code != 200:
                    raise BrokerTransportRejected(
                        await _error_code(response), response.status_code,
                    )
                if response.headers.get("content-type", "").split(";")[0].strip() != "application/json":
                    raise BrokerTransportInterrupted("broker_reply_malformed")
                content = await _bounded_body(response, MAX_REPLY_BYTES)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            # A fresh connection could not be established, so no request bytes were written.
            raise BrokerTransportUnavailable("broker_unreachable") from exc
        except httpx.TimeoutException as exc:
            raise TimeoutError("broker operation timed out after dispatch") from exc
        except _Oversized as exc:
            raise BrokerTransportInterrupted("broker_reply_oversized") from exc
        except _Truncated as exc:
            raise BrokerTransportInterrupted("broker_reply_truncated") from exc
        except (httpx.HTTPError, ssl.SSLError, OSError) as exc:
            code = "broker_reply_truncated" if headers_received else "broker_connection_lost"
            raise BrokerTransportInterrupted(code) from exc
        reply = _strict_json(content)
        if not isinstance(reply, dict):
            raise BrokerTransportInterrupted("broker_reply_malformed")
        return reply


def _peer_identity(response: httpx.Response) -> str | None:
    stream = response.extensions.get("network_stream")
    ssl_object = stream.get_extra_info("ssl_object") if stream is not None else None
    if ssl_object is None:
        return None
    certificate = ssl_object.getpeercert(binary_form=True)
    return hashlib.sha256(certificate).hexdigest() if certificate else None


class _Oversized(Exception):
    pass


class _Truncated(Exception):
    pass


async def _bounded_body(response: httpx.Response, maximum: int) -> bytes:
    declared = response.headers.get("content-length")
    expected: int | None = None
    if declared is not None:
        if not declared.isascii() or not declared.isdigit():
            raise _Truncated()
        expected = int(declared)
        if expected > maximum:
            raise _Oversized()
    content = bytearray()
    async for chunk in response.aiter_raw():
        content.extend(chunk)
        if len(content) > maximum:
            raise _Oversized()
    if expected is not None and expected != len(content):
        raise _Truncated()
    return bytes(content)


async def _error_code(response: httpx.Response) -> str:
    if response.is_redirect:
        return "broker_redirect_refused"
    try:
        content = await _bounded_body(response, MAX_ERROR_BYTES)
        error = _strict_json(content).get("error", {})
        code = error.get("code") if isinstance(error, dict) else None
    except (
        _Oversized, _Truncated, httpx.HTTPError, ssl.SSLError, OSError, AttributeError,
        BrokerTransportInterrupted,
    ):
        code = None
    return code if isinstance(code, str) and _CODE.fullmatch(code) else "broker_rejected"


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant {value}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _strict_json(content: bytes) -> Any:
    try:
        return json.loads(
            content.decode("utf-8"),
            object_pairs_hook=_unique_object, parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise BrokerTransportInterrupted("broker_reply_malformed") from exc
