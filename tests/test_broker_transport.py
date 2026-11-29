"""Phase 13F-C offline Core-to-Broker mTLS transport integration tests.

These tests exercise the real HTTP/TLS boundary: the production ``MutualTLSBrokerTransport``
talks to the real Broker FastAPI application (``synai.broker.app.create_app``) over uvicorn
with mutual TLS, and the Broker-side double validates claims against the real Core control
application over a second mTLS listener using the real ``CoreBrokerClient``.  Wire faults
use a scripted TLS server.  Certificates are generated at runtime in a temporary directory.

No container, Podman, host user, quota or service is touched.  The Broker double is
*not* sandbox or host-isolation evidence.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import ipaddress
import json
import os
import socket
import ssl
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from synai.broker.app import create_app
from synai.broker.core_client import CoreBrokerClient
from synai.broker.protocol import BrokerError, TaskClaim, sign_claim
from synai.web.broker_adapter import (
    BrokerExecutionAdapter,
    BrokerOutcomeUnknown,
    BrokerRefused,
    BrokerTransportRejected,
    BrokerTransportUnavailable,
    BrokerUnavailable,
    DisabledBrokerTransport,
)
from synai.web.broker_control import (
    BrokerControlConfig,
    build_production_task_authority,
    create_broker_control_app,
    parse_execution_targets,
)
from synai.web.broker_transport import (
    BrokerTransportConfig,
    MutualTLSBrokerTransport,
    build_client_ssl_context,
)
from synai.web.distributed import DistributedError
from synai.web.task_lifecycle import ProductionTaskRunner
from synai.web.task_reconciliation import TaskReconciliationService
from tests.broker_double import FakeBroker
from tests.test_production_tasks import TARGET_ID, ProductionTaskHarness, unittest_verifier

BROKER_DNS = "broker.synai.internal"
DUMMY_TASK = "a" * 32


def _dummy_request(task_id: str = DUMMY_TASK) -> dict[str, Any]:
    return {
        "schema_version": 1, "claim": {"task_id": task_id}, "claim_signature": "0" * 128,
        "kind": "status", "arguments": {},
    }


# -- runtime certificate authority -------------------------------------------------------


class Pki:
    """Disposable CAs and leaf credentials written with Core credential permissions."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.broker_ca_key, self.broker_ca = self._ca("synai-test-broker-ca")
        self.core_ca_key, self.core_ca = self._ca("synai-test-core-ca")
        self.other_ca_key, self.other_ca = self._ca("synai-test-untrusted-ca")
        self.broker_ca_file = self._write("broker-ca.pem", [self.broker_ca])
        self.core_ca_file = self._write("core-ca.pem", [self.core_ca])
        server, client = ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH
        loopback = [ipaddress.ip_address("127.0.0.1")]
        self.broker = self._leaf("broker", self.broker_ca_key, self.broker_ca, server, loopback, [BROKER_DNS])
        self.broker_wrong_ip = self._leaf(
            "broker-wrong-ip", self.broker_ca_key, self.broker_ca, server, [ipaddress.ip_address("127.0.0.2")], [],
        )
        self.broker_expired = self._leaf(
            "broker-expired", self.broker_ca_key, self.broker_ca, server, loopback, [], expired=True,
        )
        self.broker_revoked = self._leaf("broker-revoked", self.broker_ca_key, self.broker_ca, server, loopback, [])
        self.broker_client_eku = self._leaf(
            "broker-client-eku", self.broker_ca_key, self.broker_ca, client, loopback, [],
        )
        self.broker_untrusted = self._leaf("broker-untrusted", self.other_ca_key, self.other_ca, server, loopback, [])
        self.broker_client = self._leaf("broker-client", self.broker_ca_key, self.broker_ca, client, [], [])
        self.core_server = self._leaf("core-server", self.core_ca_key, self.core_ca, server, loopback, [])
        self.core_client = self._leaf("core-client", self.core_ca_key, self.core_ca, client, [], [])
        self.core_client_expired = self._leaf(
            "core-client-expired", self.core_ca_key, self.core_ca, client, [], [], expired=True,
        )
        self.core_client_untrusted = self._leaf(
            "core-client-untrusted", self.other_ca_key, self.other_ca, client, [], [],
        )
        self.broker_crl_file = self._crl(self.broker_ca_key, self.broker_ca, [self.broker_revoked[2]])

    @staticmethod
    def _now() -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)

    def _ca(self, name: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        now = self._now()
        cert = (
            x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=None, decipher_only=None,
            ), critical=True)
            .sign(key, hashes.SHA256())
        )
        return key, cert

    def _leaf(
        self, name: str, issuer_key: ec.EllipticCurvePrivateKey, issuer: x509.Certificate,
        usage: x509.ObjectIdentifier, ips: list[Any], names: list[str], *, expired: bool = False,
    ) -> tuple[Path, Path, int]:
        key = ec.generate_private_key(ec.SECP256R1())
        now = self._now()
        serial = x509.random_serial_number()
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(issuer.subject).public_key(key.public_key()).serial_number(serial)
            .not_valid_before(now - dt.timedelta(days=3 if expired else 0, minutes=5))
            .not_valid_after(now - dt.timedelta(days=1) if expired else now + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False,
            )
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                encipher_only=None, decipher_only=None,
            ), critical=True)
            .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
        )
        alternatives = [x509.IPAddress(ip) for ip in ips] + [x509.DNSName(item) for item in names]
        if alternatives:
            builder = builder.add_extension(x509.SubjectAlternativeName(alternatives), critical=False)
        cert = builder.sign(issuer_key, hashes.SHA256())
        cert_file = self._write(f"{name}.crt", [cert])
        key_file = self.root / f"{name}.key"
        key_file.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        ))
        key_file.chmod(0o600)
        return cert_file, key_file, serial

    def _crl(
        self, key: ec.EllipticCurvePrivateKey, issuer: x509.Certificate, serials: list[int],
        name: str = "broker-ca.crl",
    ) -> Path:
        now = self._now()
        builder = (
            x509.CertificateRevocationListBuilder().issuer_name(issuer.subject)
            .last_update(now - dt.timedelta(minutes=5)).next_update(now + dt.timedelta(days=1))
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
            .add_extension(x509.CRLNumber(1), critical=False)
        )
        for serial in serials:
            builder = builder.add_revoked_certificate(
                x509.RevokedCertificateBuilder().serial_number(serial)
                .revocation_date(now - dt.timedelta(minutes=1)).build(),
            )
        path = self.root / name
        path.write_bytes(builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
        path.chmod(0o644)
        return path

    def _write(self, name: str, certs: list[x509.Certificate]) -> Path:
        path = self.root / name
        path.write_bytes(b"".join(cert.public_bytes(serialization.Encoding.PEM) for cert in certs))
        path.chmod(0o644)
        return path


# -- disposable servers --------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _quiet(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    if isinstance(context.get("exception"), (ssl.SSLError, ConnectionError, OSError)):
        return
    loop.default_exception_handler(context)


class LoopThread:
    """Background event loop hosting the disposable Broker and Core control listeners."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.loop.set_exception_handler(_quiet)
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def run(self, coroutine: Any, timeout: float = 30) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def close(self) -> None:
        async def drain() -> None:
            tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        try:
            self.run(drain(), timeout=10)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(10)
            self.loop.close()


class Listener:
    def __init__(self, app: Any, port: int, cert: Path, key: Path, client_ca: Path) -> None:
        self.server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=port, ssl_certfile=str(cert), ssl_keyfile=str(key),
            ssl_ca_certs=str(client_ca), ssl_cert_reqs=ssl.CERT_REQUIRED, log_level="critical",
            access_log=False, timeout_graceful_shutdown=0.2,
        ))
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> Listener:
        self.task = asyncio.ensure_future(self.server.serve())
        for _ in range(250):
            if self.server.started:
                return self
            if self.task.done():
                await self.task
            await asyncio.sleep(0.02)
        raise RuntimeError("disposable listener did not start")

    async def stop(self) -> None:
        if self.task is None:
            return
        self.server.should_exit = True
        try:
            await asyncio.wait_for(asyncio.shield(self.task), timeout=5)
        except TimeoutError:
            self.server.force_exit = True
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.task = None


class PostCounter:
    """ASGI wrapper counting operation requests that reached the Broker application."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.posts = 0

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["method"] == "POST":
            self.posts += 1
        await self.app(scope, receive, send)


class HttpCoreAuthority:
    """Broker-side authority view backed by the real ``CoreBrokerClient`` over mTLS."""

    def __init__(self, service: DisposableBrokerService, public_key: bytes) -> None:
        self.service = service
        self.public_key = public_key

    @property
    def client(self) -> CoreBrokerClient:
        assert self.service.client is not None
        return self.service.client

    async def validate_live_claim(self, claim: TaskClaim, signature: str) -> bool:
        return await self.client.validate_live_claim(claim, signature)

    async def mark_operation_running(self, claim: TaskClaim, signature: str) -> None:
        await self.client.mark_operation_running(claim, signature)

    async def record_operation_state(
        self, claim: TaskClaim, signature: str, state: str, *, outcome: dict[str, Any] | None = None,
    ) -> None:
        await self.client.record_operation_state(claim, signature, state)

    async def fetch_exact_snapshot(self, claim: TaskClaim, signature: str, grant: str) -> Any:
        return await self.client.fetch_exact(claim=claim, signature=signature, grant_token=grant)

    async def validate_and_record_result(
        self, claim: TaskClaim, signature: str, envelope: dict[str, Any],
    ) -> dict[str, Any]:
        return await self.client.record_result(claim, signature, envelope)


class DisposableBrokerService:
    """Minimal service behind the real Broker app; execution is the deterministic double."""

    def __init__(self, pki: Pki, core_port: int, public_key: bytes) -> None:
        self._lifespan_active = False
        self.config = SimpleNamespace(
            core_port=core_port, core_ca_file=pki.core_ca_file,
            broker_cert_file=pki.broker_client[0], broker_key_file=pki.broker_client[1],
        )
        self.client: CoreBrokerClient | None = None
        self.fake = FakeBroker(HttpCoreAuthority(self, public_key))  # type: ignore[arg-type]
        self.fake.verifier = unittest_verifier

    async def start(self) -> None:
        self.client = CoreBrokerClient(self.config)  # type: ignore[arg-type]

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()

    async def reconcile(self, payload: Any) -> dict[str, Any]:
        try:
            reply, _ = await self.fake.reconcile(payload.request, payload.signature)
        except BrokerTransportRejected as exc:
            raise BrokerError(exc.code, "Broker refused reconciliation.", exc.status or 409) from exc
        return reply

    async def dispatch(self, payload: Any) -> dict[str, Any]:
        request = payload.model_dump(exclude_none=True)
        try:
            return await self.fake.submit(request)
        except BrokerTransportRejected as exc:
            raise BrokerError(exc.code, "Broker refused the operation.", exc.status or 409) from exc


class ScriptedBroker:
    """Raw HTTP/1.1-over-mTLS server injecting wire faults around a forwarded operation."""

    def __init__(self, fake: FakeBroker) -> None:
        self.fake = fake
        self.faults: dict[str, str] = {}
        self.posts: list[dict[str, Any]] = []
        self.gets = 0
        self.server: asyncio.base_events.Server | None = None
        self.handlers: set[asyncio.Task[Any]] = set()

    async def start(self, port: int, context: ssl.SSLContext) -> None:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", port, ssl=context)

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
        for task in list(self.handlers):
            task.cancel()
        await asyncio.gather(*self.handlers, return_exceptions=True)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        current = asyncio.current_task()
        assert current is not None
        self.handlers.add(current)
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
                method = head[0].split(" ")[0]
                headers = {
                    name.strip().lower(): value.strip()
                    for name, value in (line.split(":", 1) for line in head[1:] if ":" in line)
                }
                body = await reader.readexactly(int(headers.get("content-length", "0")))
                if method == "GET":
                    self.gets += 1
                    self._respond(writer, 200, b'{"status":"alive"}')
                    await writer.drain()
                    continue
                request = json.loads(body)
                self.posts.append(request)
                mode = self.faults.get(request["kind"])
                if mode == "hang_before_forward":
                    await asyncio.sleep(3600)
                if mode == "redirect":
                    self._respond(writer, 307, b"", extra=b"location: https://127.0.0.1:1/v1/elsewhere\r\n")
                    await writer.drain()
                    continue
                try:
                    status, data = 200, json.dumps(await self.fake.submit(request)).encode()
                except BrokerTransportRejected as exc:
                    status = exc.status or 409
                    data = json.dumps({"error": {"code": exc.code, "message": "refused"}}).encode()
                if mode == "drop":
                    writer.transport.abort()
                    return
                if mode == "hang":
                    await asyncio.sleep(3600)
                if mode == "truncate":
                    self._respond(writer, status, data[: len(data) // 2], length=len(data))
                    await writer.drain()
                    writer.transport.abort()
                    return
                if mode == "oversized":
                    writer.write(
                        b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ntransfer-encoding: chunked\r\n\r\n",
                    )
                    chunk = b"x" * (1024 * 1024)
                    for _ in range(10):
                        writer.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                        await writer.drain()
                    writer.transport.abort()
                    return
                if mode == "html":
                    self._respond(writer, status, data, content_type=b"text/html")
                elif mode == "duplicate_keys":
                    self._respond(writer, status, b'{"status":"completed","status":"failed"}')
                else:
                    self._respond(writer, status, data)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError, OSError, ValueError):
            pass
        finally:
            self.handlers.discard(current)
            writer.transport.abort()

    @staticmethod
    def _respond(
        writer: asyncio.StreamWriter, status: int, body: bytes, *, length: int | None = None,
        content_type: bytes = b"application/json", extra: bytes = b"",
    ) -> None:
        writer.write(
            b"HTTP/1.1 %d X\r\ncontent-type: %s\r\ncontent-length: %d\r\n%s\r\n"
            % (status, content_type, len(body) if length is None else length, extra) + body,
        )


def _server_context(pki: Pki) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(pki.broker[0]), str(pki.broker[1]))
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=str(pki.core_ca_file))
    return context


# -- shared fixtures -----------------------------------------------------------------------


class TransportFixture(ProductionTaskHarness):
    pki: Pki

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._pki_root = tempfile.TemporaryDirectory()
        cls.pki = Pki(Path(cls._pki_root.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._pki_root.cleanup()
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        self.servers = LoopThread()
        self.addCleanup(self.servers.close)

    def transport_config(self, port: int, **overrides: Any) -> BrokerTransportConfig:
        options: dict[str, Any] = {
            "broker_ca_file": self.pki.broker_ca_file,
            "client_cert_file": self.pki.core_client[0], "client_key_file": self.pki.core_client[1],
            "port": port, "connect_timeout": 0.5, "read_timeout": 3.0, "write_timeout": 3.0,
            "pre_dispatch_timeout": 1.0, "operation_timeout": 3.0,
        }
        options.update(overrides)
        return BrokerTransportConfig(**options)

    def runner_for(self, transport: MutualTLSBrokerTransport) -> ProductionTaskRunner:
        self.adapter = BrokerExecutionAdapter(self.tasks, self.authority, transport, operation_timeout=5)
        return self.make_runner()

    def execute(self, task_id: str, config: BrokerTransportConfig, **options: Any) -> dict[str, Any]:
        async def scenario() -> dict[str, Any]:
            async with MutualTLSBrokerTransport(config) as transport:
                return await self.runner_for(transport).execute(task_id, **options)

        return self.run_async(scenario())

    def submit(self, config: BrokerTransportConfig, request: dict[str, Any]) -> dict[str, Any]:
        async def scenario() -> dict[str, Any]:
            async with MutualTLSBrokerTransport(config) as transport:
                return await transport.submit(request)

        return self.run_async(scenario())

    def operation(self, task_id: str, kind: str) -> tuple[str, str | None]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT state, error_code FROM production_task_operations WHERE task_id = ? AND kind = ? "
                "ORDER BY rowid DESC LIMIT 1", (task_id, kind),
            ).fetchone()
        return row[0], row[1]

    def assert_uncertain_fenced(self, task_id: str, code: str, *, now: int | None = None) -> None:
        task = self.tasks.task(task_id)
        self.assertEqual((task["state"], task["failure_code"]), ("uncertain", code))
        self.assertEqual(self.slot_holder(), task_id)
        self.assertNotIn("issued", self.claim_states(task_id))
        # The uncertain task cannot be resumed and fences every other admission.
        with self.assertRaises(DistributedError):
            self.run_async(self.make_runner(owner_id="0f" * 16).execute(task_id))
        outcome = self.tasks.reconcile_uncertain(task_id, now=now)
        self.assertEqual((outcome["state"], outcome["reconciled"]), ("uncertain", False))
        self.assertEqual(self.slot_holder(), task_id)


class MutualTLSBrokerFixture(TransportFixture):
    """Real Core control app and real Broker app on loopback mTLS listeners."""

    def setUp(self) -> None:
        super().setUp()
        self.core_port = _free_port()
        self.broker_port = _free_port()
        self.start_core(targets=(self.target,))
        self.service, self.counter, self.broker_listener = self.start_broker(self.broker_port, self.pki.broker)

    def start_core(self, *, targets: tuple[Any, ...]) -> None:
        config = BrokerControlConfig(
            enabled=True, port=self.core_port, broker_ca_file=self.pki.broker_ca_file,
            core_cert_file=self.pki.core_server[0], core_key_file=self.pki.core_server[1],
            signing_key=self.authority.signing_key, deployment_id=self.authority.deployment_id,
            execution_targets=targets,
        )
        services = SimpleNamespace(ready=True, snapshots=self.store, database=self.database)
        self.control_app = create_broker_control_app(
            SimpleNamespace(state=SimpleNamespace(services=services)), config,  # type: ignore[arg-type]
        )
        self.core_listener = self.servers.run(Listener(
            self.control_app, self.core_port, self.pki.core_server[0], self.pki.core_server[1],
            self.pki.broker_ca_file,
        ).start())
        self.addCleanup(self.servers.run, self.core_listener.stop())

    def start_broker(
        self, port: int, credential: tuple[Path, Path, int],
    ) -> tuple[DisposableBrokerService, PostCounter, Listener]:
        service = DisposableBrokerService(self.pki, self.core_port, self.authority.public_key)
        counter = PostCounter(create_app(service))  # type: ignore[arg-type]
        listener = self.servers.run(
            Listener(counter, port, credential[0], credential[1], self.pki.core_ca_file).start(),
        )
        self.addCleanup(lambda servers=self.servers: servers.run(listener.stop()))
        return service, counter, listener

    def config(self, **overrides: Any) -> BrokerTransportConfig:
        return self.transport_config(self.broker_port, **overrides)


# -- tests -----------------------------------------------------------------------------------


class TransportConfigurationTests(TransportFixture):
    def test_endpoint_identity_timeouts_and_credentials_are_validated(self):
        self.transport_config(_free_port()).validate()
        with self.assertRaises(ValueError):
            self.transport_config(0).validate()
        for overrides in (
            {"host": "10.0.0.5"}, {"host": "broker.example"}, {"host": "0.0.0.0"},
            {"server_name": "bad name!"}, {"connect_timeout": 0}, {"operation_timeout": 601},
            {"pre_dispatch_timeout": 0.1, "connect_timeout": 0.5},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.transport_config(1, **overrides).validate()
        self.transport_config(1, host="::1").validate()
        self.transport_config(1, server_name=BROKER_DNS).validate()
        root = Path(self.pki.root)
        loose = root / "loose.key"
        loose.write_bytes(self.pki.core_client[1].read_bytes())
        loose.chmod(0o640)
        link = root / "link.key"
        link.unlink(missing_ok=True)
        link.symlink_to(self.pki.core_client[1])
        empty = root / "empty.pem"
        empty.write_bytes(b"")
        empty.chmod(0o644)
        for overrides in ({"client_key_file": loose}, {"client_key_file": link}, {"broker_ca_file": empty}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.transport_config(1, **overrides).validate()

    def test_environment_configuration_is_explicit(self):
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            BrokerTransportConfig.from_env()
        environment = {
            "SYNAI_CORE_BROKER_TRANSPORT_CA": str(self.pki.broker_ca_file),
            "SYNAI_CORE_BROKER_CLIENT_CERT": str(self.pki.core_client[0]),
            "SYNAI_CORE_BROKER_CLIENT_KEY": str(self.pki.core_client[1]),
            "HTTPS_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9",
            "SSL_CERT_FILE": str(self.pki.core_ca_file),
        }
        with mock.patch.dict(os.environ, environment, clear=True):
            selected = BrokerTransportConfig.from_env()
            self.assertEqual((selected.host, selected.port, selected.server_name), ("127.0.0.1", 8766, None))
            context = build_client_ssl_context(selected)
            transport = MutualTLSBrokerTransport(selected)
            self.run_async(transport.aclose())
        with mock.patch.dict(os.environ, {**environment, "SYNAI_CORE_BROKER_ENDPOINT_HOST": "192.0.2.1"}, clear=True):
            with self.assertRaises(ValueError):
                BrokerTransportConfig.from_env()
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_3)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertTrue(context.verify_flags & ssl.VERIFY_X509_STRICT)
        # Only the configured Broker CA is trusted; no system or environment trust store.
        self.assertEqual(
            [cert["subject"] for cert in context.get_ca_certs()],
            [((("commonName", "synai-test-broker-ca"),),)],
        )
        self.assertFalse(transport._client._trust_env)
        self.assertFalse(transport._client.follow_redirects)

    def test_adapter_and_runner_budgets_preserve_uncertainty_and_c1(self):
        transport = MutualTLSBrokerTransport(self.transport_config(1, pre_dispatch_timeout=5.0))
        self.addCleanup(lambda: self.run_async(transport.aclose()))
        with self.assertRaises(ValueError):
            BrokerExecutionAdapter(self.tasks, self.authority, transport, operation_timeout=5)
        adapter = BrokerExecutionAdapter(self.tasks, self.authority, transport, operation_timeout=200)
        with self.assertRaises(ValueError):
            ProductionTaskRunner(self.tasks, adapter, self.worker, self.store, self.provider, requested_model="coder")

    def test_production_authority_configuration_is_separate_from_the_test_gate(self):
        targets = parse_execution_targets(f"{TARGET_ID}:{'cd' * 32}:python-dev:small")
        self.assertEqual(targets, (self.target,))
        for value in (
            "x:y", f"{TARGET_ID}:{'cd' * 31}:python-dev:small",
            f"{TARGET_ID}:{'cd' * 32}:python-dev:small,{TARGET_ID}:{'cd' * 32}:python-dev:small",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_execution_targets(value)
        common = {
            "enabled": True, "port": 8767, "broker_ca_file": self.pki.broker_ca_file,
            "core_cert_file": self.pki.core_server[0], "core_key_file": self.pki.core_server[1],
            "signing_key": b"\x02" * 32, "deployment_id": "ef" * 16,
        }
        with self.assertRaises(ValueError):
            BrokerControlConfig(**common, integration_test_token="token", execution_targets=targets)
        self.assertIsNone(build_production_task_authority(self.database, BrokerControlConfig(**common)))
        self.assertIsNone(build_production_task_authority(
            self.database, BrokerControlConfig(**common, integration_test_token="token"),
        ))
        production = build_production_task_authority(
            self.database, BrokerControlConfig(**common, execution_targets=targets),
        )
        self.assertEqual(production.targets, {TARGET_ID: self.target})
        environment = {
            "SYNAI_CORE_BROKER_CONTROL": "1", "SYNAI_CORE_BROKER_CA": str(self.pki.broker_ca_file),
            "SYNAI_CORE_BROKER_CERT": str(self.pki.core_server[0]),
            "SYNAI_CORE_BROKER_KEY": str(self.pki.core_server[1]),
            "SYNAI_CORE_BROKER_SIGNING_KEY": "02" * 32, "SYNAI_CORE_BROKER_DEPLOYMENT_ID": "ef" * 16,
            "SYNAI_CORE_BROKER_EXECUTION_TARGETS": f"{TARGET_ID}:{'cd' * 32}:python-dev:small",
        }
        with mock.patch.dict(os.environ, environment, clear=True):
            self.assertEqual(BrokerControlConfig.from_env().execution_targets, targets)
        with mock.patch.dict(os.environ, {
            **environment, "SYNAI_CORE_BROKER_TEST_MODE": "1", "SYNAI_CORE_BROKER_TEST_TOKEN": "t" * 43,
        }, clear=True), self.assertRaises(ValueError):
            BrokerControlConfig.from_env()
        writable = Path(self.pki.root) / "group-writable-ca.pem"
        writable.write_bytes(self.pki.broker_ca_file.read_bytes())
        writable.chmod(0o664)
        with mock.patch.dict(os.environ, {**environment, "SYNAI_CORE_BROKER_CA": str(writable)}, clear=True):
            with self.assertRaises(ValueError):
                BrokerControlConfig.from_env()

    def test_credential_locations_and_crl_content_cannot_add_trust(self):
        root = Path(self.pki.root)
        shared = root / "shared"
        shared.mkdir(exist_ok=True)
        shared.chmod(0o777)
        self.addCleanup(shared.chmod, 0o700)
        exposed = shared / "broker-ca.pem"
        exposed.write_bytes(self.pki.broker_ca_file.read_bytes())
        exposed.chmod(0o644)
        with self.assertRaises(ValueError):
            self.transport_config(1, broker_ca_file=exposed).validate()
        smuggled = root / "smuggled.crl"
        smuggled.write_bytes(
            self.pki.broker_crl_file.read_bytes()
            + self.pki.other_ca.public_bytes(serialization.Encoding.PEM)
        )
        smuggled.chmod(0o644)
        foreign = self.pki._crl(self.pki.core_ca_key, self.pki.core_ca, [], "foreign.crl")
        for crl in (smuggled, foreign):
            with self.subTest(crl=crl.name), self.assertRaises(ValueError):
                build_client_ssl_context(self.transport_config(1, broker_crl_file=crl))
        build_client_ssl_context(self.transport_config(1, broker_crl_file=self.pki.broker_crl_file))
        # An ancestor writable by others (without the sticky bit) can swap the checked parent.
        inner = shared / "inner"
        inner.mkdir(exist_ok=True)
        inner.chmod(0o700)
        nested = inner / "broker-ca.pem"
        nested.write_bytes(self.pki.broker_ca_file.read_bytes())
        nested.chmod(0o644)
        with self.assertRaises(ValueError):
            self.transport_config(1, broker_ca_file=nested).validate()
        # A CRL copy substituted with certificates before loading cannot add trust anchors.
        substituted = self.pki.broker_crl_file.read_text() + self.pki.other_ca.public_bytes(
            serialization.Encoding.PEM,
        ).decode("ascii")
        with mock.patch("synai.web.broker_transport._verified_crl", return_value=substituted):
            with self.assertRaises(ValueError):
                build_client_ssl_context(self.transport_config(1, broker_crl_file=self.pki.broker_crl_file))

    def test_transport_is_not_reachable_from_routes_chat_or_entrypoints(self):
        root = Path(__file__).resolve().parents[1] / "synai"
        for relative in (
            "web/app.py", "web/chat.py", "web/cli.py", "web/broker_control.py", "web/task_lifecycle.py",
            "web/schemas.py", "web/projects.py", "broker/app.py", "broker/cli.py",
        ):
            source = (root / relative).read_text(encoding="utf-8")
            for forbidden in ("broker_transport", "MutualTLSBrokerTransport"):
                self.assertNotIn(forbidden, source, f"{relative} must not reference {forbidden}")

    def test_malformed_and_oversized_requests_are_refused_before_transmission(self):
        config = self.transport_config(_free_port())
        oversized = _dummy_request()
        oversized["arguments"] = {"content": "x" * (2 * 1024 * 1024 + 1)}
        cases = {
            "broker_request_invalid": [
                {**_dummy_request(), "schema_version": 2}, {**_dummy_request(), "claim": {"task_id": "../x"}},
                {"schema_version": 1}, {**_dummy_request(), "arguments": {"bad": float("nan")}},
            ],
            "broker_request_too_large": [oversized],
        }
        for code, requests in cases.items():
            for request in requests:
                with self.subTest(code=code), self.assertRaises(BrokerTransportUnavailable) as refused:
                    self.submit(config, request)
                self.assertEqual(str(refused.exception), code)


class MutualTLSIntegrationTests(MutualTLSBrokerFixture):
    def test_full_supervised_lifecycle_over_mutual_tls_and_replay_is_refused(self):
        task_id, approval = self.approved()
        report = self.execute(task_id, self.config())
        self.assertEqual(report["state"], "completed", report)
        self.assertEqual(report["result"]["plan_digest"], approval["plan_digest"])
        self.assertIsNotNone(self.control_app.state.production_authority)
        kinds = [kind for _, kind in self.service.fake.log]
        self.assertEqual(kinds[:2], ["prepare", "start"])
        self.assertEqual(kinds[-3:], ["complete", "collect", "remove"])
        self.assertEqual(self.counter.posts, len(self.service.fake.requests))
        self.assertEqual(set(self.claim_states(task_id)), {"completed"})
        self.assertIsNone(self.slot_holder())
        captured = self.service.fake.requests[1]
        # Duplicate delivery to the same Broker is refused by the Broker's replay set.
        with self.assertRaises(BrokerTransportRejected) as duplicate:
            self.submit(self.config(), captured)
        self.assertEqual((duplicate.exception.code, duplicate.exception.status), ("claim_replayed", 409))
        # A Broker that lost its replay memory still cannot run it: Core refuses the closed claim.
        self.service.fake.seen_claims.clear()
        with self.assertRaises(BrokerTransportRejected) as replay:
            self.submit(self.config(), captured)
        self.assertEqual(replay.exception.code, "stale_fence")
        self.assertEqual(len(self.service.fake.log), len(kinds))

        async def raw(path: str, content: bytes) -> httpx.Response:
            context = build_client_ssl_context(self.config())
            async with httpx.AsyncClient(verify=context, trust_env=False) as client:
                return await client.post(
                    f"https://127.0.0.1:{self.broker_port}{path}", content=content,
                    headers={"content-type": "application/json"},
                )

        other = self.create("create-key-0009")
        mismatch = self.run_async(raw(f"/v1/tasks/{other}/operations", json.dumps(captured).encode()))
        self.assertEqual((mismatch.status_code, mismatch.json()["error"]["code"]), (403, "task_binding_mismatch"))
        malformed = self.run_async(raw(f"/v1/tasks/{task_id}/operations", b'{"schema_version":1,'))
        self.assertEqual((malformed.status_code, malformed.json()["error"]["code"]), (422, "request_invalid"))
        huge = self.run_async(raw(f"/v1/tasks/{task_id}/operations", b"x" * (2 * 1024 * 1024 + 1)))
        self.assertEqual((huge.status_code, huge.json()["error"]["code"]), (413, "request_too_large"))
        self.assertEqual(len(self.service.fake.log), len(kinds))

    def test_reconciliation_refuses_before_dispatch_without_stream_leaf_pinning(self):
        leaf = x509.load_pem_x509_certificate(self.pki.broker[0].read_bytes())
        served = hashlib.sha256(leaf.public_bytes(serialization.Encoding.DER)).hexdigest()
        fake = self.service.fake
        fake.identity = served
        fake.faults = {"verify": "drop_reply"}
        task_id, _ = self.approved()
        report = self.execute(task_id, self.config())
        self.assertEqual(report["state"], "uncertain", report)
        fake.faults = {}

        async def reconcile(identity: str) -> None:
            async with MutualTLSBrokerTransport(self.config()) as transport:
                service = TaskReconciliationService(
                    self.tasks, self.authority, transport, broker_identity=identity, allow_removal=True,
                )
                try:
                    view = service.inspect(task_id, project_id=self.project_id, principal_token_hash=self.web_principal)
                    self.assertEqual(view["capabilities"], {"broker_evidence": False, "allocation_removal": False})
                    with self.assertRaises(DistributedError) as refused:
                        await service.request_evidence(
                            task_id, project_id=self.project_id, mode="remove",
                            principal_token_hash=self.web_principal, confirm_task_id=task_id,
                        )
                    self.assertEqual(refused.exception.code, "broker_peer_pinning_unavailable")
                    with self.assertRaises(BrokerTransportUnavailable) as direct:
                        await transport.reconcile({}, "signature")
                    self.assertEqual(str(direct.exception), "broker_peer_pinning_unavailable")
                finally:
                    service.close()

        # A trusted chain is not enough: evidence must come from the configured Broker deployment.
        posts_before = self.counter.posts
        self.run_async(reconcile("0" * 64))
        self.assertEqual(self.counter.posts, posts_before, "wrong Broker leaf received signed reconciliation")
        self.assertEqual(self.slot_holder(), task_id)
        self.run_async(reconcile(served))
        self.assertEqual(self.counter.posts, posts_before)
        self.assertEqual(self.slot_holder(), task_id)

    def test_production_claims_fail_closed_without_production_authority(self):
        self.servers.run(self.core_listener.stop())
        self.start_core(targets=())
        task_id, _ = self.approved()
        report = self.execute(task_id, self.config())
        self.assertEqual((report["state"], report["failure_code"]),
                         ("uncertain", "broker_prepare_allocation_unknown"), report)
        self.assertIsNone(self.control_app.state.production_authority)
        self.assertEqual(self.service.fake.log, [])
        self.assertNotIn("issued", self.claim_states(task_id))
        self.assertEqual(self.slot_holder(), task_id)

    def test_invalid_cross_task_and_cross_project_claims_are_refused(self):
        task_id, _ = self.approved()
        other_task = self.create("create-key-0002")
        other_project = str(self.registry.create_project("Other project", "project-key-000002").project_id)
        owner = self.tasks.acquire_owner(task_id, "09" * 16)
        self.tasks.admit(owner)

        def resign(**changes: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
            def mutate(request: dict[str, Any]) -> dict[str, Any]:
                claim = TaskClaim.from_dict({**request["claim"], **changes})
                return {**request, "claim": claim.to_dict(), "claim_signature": sign_claim(claim, self.authority.signing_key)}
            return mutate

        def flip(request: dict[str, Any]) -> dict[str, Any]:
            signature = request["claim_signature"]
            return {**request, "claim_signature": ("1" if signature[0] == "0" else "0") + signature[1:]}

        def tamper(request: dict[str, Any]) -> dict[str, Any]:
            return {**request, "arguments": {"path": "tests/test_calc.py"}}

        class Mutating:
            def __init__(self, inner: MutualTLSBrokerTransport, mutate: Callable[[dict[str, Any]], dict[str, Any]]):
                self.inner = inner
                self.mutate = mutate
                self.pre_dispatch_timeout = inner.pre_dispatch_timeout

            async def submit(self, request: dict[str, Any]) -> dict[str, Any]:
                return await self.inner.submit(self.mutate(request))

        async def scenario() -> list[str]:
            codes = []
            async with MutualTLSBrokerTransport(self.config()) as transport:
                adapter = BrokerExecutionAdapter(self.tasks, self.authority, transport, operation_timeout=5)
                await adapter.execute(owner, "prepare", {})
                await adapter.execute(owner, "start", {})
                self.tasks.advance(owner, "executing")
                for mutate in (
                    flip, resign(task_id=other_task), resign(project_id=other_project), tamper,
                ):
                    hostile = BrokerExecutionAdapter(
                        self.tasks, self.authority, Mutating(transport, mutate), operation_timeout=5,
                    )
                    with self.assertRaises(BrokerRefused) as refused:
                        await hostile.execute(owner, "read_file", {"path": "app/calc.py"})
                    codes.append(refused.exception.code)
            return codes

        codes = self.run_async(scenario())
        self.assertEqual(codes, [
            "claim_auth_invalid", "stale_fence", "stale_fence", "operation_arguments_mismatch",
        ])
        self.assertEqual([kind for _, kind in self.service.fake.log], ["prepare", "start"])
        self.assertEqual(self.claim_states(task_id).count("failed"), 4)
        self.assertNotIn("issued", self.claim_states(task_id))

    def test_expired_and_revoked_execution_authority_is_refused_by_core_over_mtls(self):
        statements = {
            "expired": "UPDATE broker_task_authorizations SET expires_at = 1 WHERE task_id = ?",
            "revoked": "UPDATE broker_task_authorizations SET revoked_at = 1 WHERE task_id = ?",
        }
        for index, (name, statement) in enumerate(statements.items()):
            with self.subTest(name=name):
                task_id, _ = self.approved(f"authority-key-{index:02d}")
                original = self.authority.issue_claim

                def issue(task, operation_id, kind, arguments, *, statement=statement):
                    issued = original(task, operation_id, kind, arguments)
                    if kind == "start":
                        self.sql(statement, (task,))
                    return issued

                before = len(self.service.fake.log)
                with mock.patch.object(self.authority, "issue_claim", side_effect=issue):
                    report = self.execute(task_id, self.config())
                self.assertNotEqual(report["state"], "completed")
                self.assertEqual([kind for _, kind in self.service.fake.log[before:]], ["prepare"])
                self.assertEqual(self.operation(task_id, "start"), ("failed", "stale_fence"))
                self.assertNotIn("issued", self.claim_states(task_id))
                if self.slot_holder() == task_id:
                    self.sql("DELETE FROM production_execution_slot WHERE task_id = ?", (task_id,))

    def test_mutual_tls_identity_failures_are_refused_before_dispatch(self):
        alternate = {}
        for name in ("broker_wrong_ip", "broker_expired", "broker_revoked", "broker_client_eku", "broker_untrusted"):
            port = _free_port()
            _, counter, _ = self.start_broker(port, getattr(self.pki, name))
            alternate[name] = (port, counter)
        other_ca = self.pki._write("other-ca.pem", [self.pki.other_ca])
        cases = {
            "untrusted client": (self.broker_port, {
                "client_cert_file": self.pki.core_client_untrusted[0],
                "client_key_file": self.pki.core_client_untrusted[1],
            }),
            "expired client": (self.broker_port, {
                "client_cert_file": self.pki.core_client_expired[0],
                "client_key_file": self.pki.core_client_expired[1],
            }),
            "client identity used as server trust": (self.broker_port, {"broker_ca_file": other_ca}),
            "wrong server name": (self.broker_port, {"server_name": "other.synai.internal"}),
            "wrong server address": (alternate["broker_wrong_ip"][0], {}),
            "expired server": (alternate["broker_expired"][0], {}),
            "revoked server": (alternate["broker_revoked"][0], {"broker_crl_file": self.pki.broker_crl_file}),
            "server lacks serverAuth": (alternate["broker_client_eku"][0], {}),
            "untrusted server": (alternate["broker_untrusted"][0], {}),
        }
        for name, (port, overrides) in cases.items():
            with self.subTest(name=name), self.assertRaises(BrokerTransportUnavailable) as refused:
                self.submit(self.transport_config(port, **overrides), _dummy_request())
            self.assertEqual(str(refused.exception), "broker_unreachable")
        self.assertEqual(self.counter.posts, 0)
        self.assertEqual(sum(counter.posts for _, counter in alternate.values()), 0)
        # Positive controls: DNS identity binding and an operator CRL accept the valid Broker.
        for overrides in ({"server_name": BROKER_DNS}, {"broker_crl_file": self.pki.broker_crl_file}):
            with self.assertRaises(BrokerTransportRejected) as rejected:
                self.submit(self.config(**overrides), _dummy_request())
            self.assertEqual(rejected.exception.status, 422)
        self.assertEqual(self.counter.posts, 2)

        async def without_client_certificate() -> None:
            context = ssl.create_default_context(cafile=str(self.pki.broker_ca_file))
            async with httpx.AsyncClient(verify=context, trust_env=False, timeout=2) as client:
                await client.get(f"https://127.0.0.1:{self.broker_port}/health")

        with self.assertRaises(httpx.TransportError):
            self.run_async(without_client_certificate())

        # End to end, an identity failure fails the claim before dispatch and releases the slot.
        task_id, _ = self.approved()
        report = self.execute(task_id, self.transport_config(alternate["broker_untrusted"][0]))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "broker_unreachable"))
        self.assertEqual(self.claim_states(task_id), ["failed"])
        self.assertIsNone(self.slot_holder())

    def test_result_digest_and_provenance_mismatch_is_uncertain(self):
        self.service.fake.faults = {"start": "tamper_result"}
        task_id, _ = self.approved()
        report = self.execute(task_id, self.config())
        # The runner reports the specific integrity failure; the operation records the bounded class.
        self.assertEqual((report["state"], report["failure_code"]), ("uncertain", "broker_result_mismatch"))
        self.assertEqual(self.operation(task_id, "start"), ("uncertain", "broker_result_invalid"))
        self.assert_uncertain_fenced(task_id, "broker_result_mismatch")

    def test_cancellation_between_operations_cleans_up_over_mtls(self):
        cancellation = threading.Event()
        self.provider.on_step = cancellation.set
        task_id, _ = self.approved()
        report = self.execute(task_id, self.config(), cancellation=cancellation)
        self.assertEqual((report["state"], report["failure_code"]), ("cancelled", "task_cancelled"))
        self.assertEqual(self.service.fake.log[-1][1], "remove")
        self.assertIsNone(self.slot_holder())

    def test_cancellation_in_flight_is_uncertain_and_not_retried(self):
        self.service.fake.faults = {"start": "hang"}
        task_id, _ = self.approved()

        async def scenario() -> None:
            async with MutualTLSBrokerTransport(self.config()) as transport:
                running = asyncio.ensure_future(self.runner_for(transport).execute(task_id))
                await self._wait_for_kind("start")
                running.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await running

        self.run_async(scenario())
        self.assertEqual(self.operation(task_id, "start"), ("uncertain", "operation_cancelled_in_flight"))
        row = self.tasks.task(task_id)
        self.assertIsNotNone(row["owner_id"])
        self.assert_uncertain_fenced(task_id, "execution_cancelled_in_flight", now=row["owner_expires_at"] + 1)
        self.assertEqual([r["kind"] for r in self.service.fake.requests].count("start"), 1)

    def test_transport_shutdown_with_in_flight_request_is_uncertain(self):
        self.service.fake.faults = {"start": "hang"}
        task_id, _ = self.approved()

        async def scenario() -> dict[str, Any]:
            transport = MutualTLSBrokerTransport(self.config())
            running = asyncio.ensure_future(self.runner_for(transport).execute(task_id))
            await self._wait_for_kind("start")
            await transport.aclose()
            report = await asyncio.wait_for(running, 10)
            with self.assertRaises(BrokerTransportUnavailable) as closed:
                await transport.submit(_dummy_request())
            self.assertEqual(str(closed.exception), "broker_transport_closed")
            return report

        report = self.run_async(scenario())
        self.assertEqual((report["state"], report["failure_code"]), ("uncertain", "broker_transport_shutdown"))
        self.assertEqual(self.operation(task_id, "start"), ("uncertain", "broker_transport_shutdown"))
        self.assert_uncertain_fenced(task_id, "broker_transport_shutdown")
        self.assertEqual([r["kind"] for r in self.service.fake.requests].count("start"), 1)

    def _restart_during(self, fault: str) -> tuple[str, dict[str, Any]]:
        self.service.fake.faults = {"start": fault}
        task_id, _ = self.approved()

        async def scenario() -> dict[str, Any]:
            async with MutualTLSBrokerTransport(self.config()) as transport:
                running = asyncio.ensure_future(self.runner_for(transport).execute(task_id))
                await self._wait_for_kind("start")
                if fault == "hang_after_start":
                    await self._wait_for_claim(task_id, "running")
                await asyncio.to_thread(self.servers.run, self.broker_listener.stop())
                self.restarted = await asyncio.to_thread(self.start_broker, self.broker_port, self.pki.broker)
                return await asyncio.wait_for(running, 15)

        return task_id, self.run_async(scenario())

    def _assert_replay_refused_after_restart(self) -> None:
        captured = next(r for r in self.service.fake.requests if r["kind"] == "start")
        service, counter, _ = self.restarted
        with self.assertRaises(BrokerTransportRejected) as replay:
            self.submit(self.config(), captured)
        self.assertEqual(replay.exception.code, "stale_fence")
        self.assertEqual(service.fake.log, [])
        self.assertNotIn("start", [r["kind"] for r in service.fake.requests[:-1]])

    def test_broker_restart_after_operation_started_is_uncertain_and_replay_is_refused(self):
        task_id, report = self._restart_during("hang_after_start")
        self.assertEqual(report["state"], "uncertain", report)
        # Core holds the claim as running, so any reply or loss is an unknown outcome.
        self.assertEqual(self.operation(task_id, "start")[0], "uncertain")
        self.assertNotIn("completed", self.claim_states(task_id)[1:])
        self.assert_uncertain_fenced(task_id, report["failure_code"])
        self.assertEqual([r["kind"] for r in self.service.fake.requests].count("start"), 1)
        self._assert_replay_refused_after_restart()

    def test_broker_restart_before_core_admission_fails_claim_and_never_reports_success(self):
        task_id, report = self._restart_during("hang")
        # The Broker never marked the claim running at Core, so Core fences it as failed; the
        # cleanup that races the restart is unproven, so the task still holds the slot.
        self.assertNotEqual(report["state"], "completed", report)
        self.assertEqual(self.operation(task_id, "start")[0], "failed")
        self.assertNotIn("issued", self.claim_states(task_id))
        if report["state"] == "uncertain":
            self.assert_uncertain_fenced(task_id, report["failure_code"])
        self._assert_replay_refused_after_restart()

    async def _wait_for_claim(self, task_id: str, state: str) -> None:
        for _ in range(500):
            if state in self.claim_states(task_id):
                return
            await asyncio.sleep(0.01)
        self.fail(f"no {state} claim")

    def _wait_for_kind(self, kind: str) -> Any:
        async def wait() -> None:
            for _ in range(500):
                if any(request["kind"] == kind for request in self.service.fake.requests):
                    return
                await asyncio.sleep(0.01)
            self.fail(f"{kind} was not dispatched")

        return wait()


class WireFailureTests(TransportFixture):
    """Wire faults after a possible dispatch, using the in-process Broker double for effects."""

    def setUp(self) -> None:
        super().setUp()
        self.port = _free_port()
        self.scripted = ScriptedBroker(self.broker)
        self.servers.run(self.scripted.start(self.port, _server_context(self.pki)))
        self.addCleanup(lambda servers=self.servers, scripted=self.scripted: servers.run(scripted.stop()))

    def test_post_dispatch_wire_failures_are_uncertain_and_never_retried(self):
        expected = {
            "drop": "broker_connection_lost",
            "truncate": "broker_reply_truncated",
            "oversized": "broker_reply_oversized",
            "html": "broker_reply_malformed",
            "duplicate_keys": "broker_reply_malformed",
            "hang": "operation_timeout",
            "hang_before_forward": "operation_timeout",
        }
        for mode, code in expected.items():
            with self.subTest(mode=mode):
                self.setUp()
                self.scripted.faults = {"start": mode}
                task_id, _ = self.approved(f"wire-key-{mode}")
                started = time.monotonic()
                report = self.execute(task_id, self.transport_config(self.port, operation_timeout=1.0))
                self.assertLess(time.monotonic() - started, 10)
                self.assertEqual((report["state"], report["failure_code"]), ("uncertain", code), report)
                self.assertEqual(self.operation(task_id, "start"), ("uncertain", code))
                starts = [request for request in self.scripted.posts if request["kind"] == "start"]
                self.assertEqual(len(starts), 1, "a possibly dispatched operation must not be retried")
                self.assertEqual(
                    ("start" in [kind for _, kind in self.broker.log]), mode != "hang_before_forward",
                )
                other, _ = self.approved(f"wire-key-{mode}-b")
                busy = self.execute(other, self.transport_config(self.port))
                self.assertEqual(busy["failure_code"], "execution_slot_busy")
                self.assert_uncertain_fenced(task_id, code)
                # Replaying the captured request cannot resume the uncertain operation.
                log = list(self.broker.log)
                self.scripted.faults = {}
                self.broker.seen_claims.clear()
                with self.assertRaises(BrokerTransportRejected):
                    self.submit(self.transport_config(self.port), starts[0])
                self.assertEqual(self.broker.log, log)

    def test_redirects_are_not_followed(self):
        self.scripted.faults = {"prepare": "redirect"}
        task_id, _ = self.approved()
        report = self.execute(task_id, self.transport_config(self.port))
        self.assertEqual((report["state"], report["failure_code"]),
                         ("uncertain", "broker_prepare_allocation_unknown"))
        self.assertEqual(len(self.scripted.posts), 1)
        self.assertEqual(self.claim_states(task_id), ["uncertain"])
        self.assertEqual(self.broker.log, [])
        self.assertEqual(self.slot_holder(), task_id)

    def test_timeout_and_refusal_before_transmission_are_unavailable(self):
        silent_port = _free_port()
        accepted: list[Any] = []

        async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            accepted.append(writer)
            await asyncio.sleep(3600)

        server = self.servers.run(asyncio.start_server(silent, "127.0.0.1", silent_port))
        self.addCleanup(lambda loop=self.servers.loop: loop.call_soon_threadsafe(server.close))
        for port, code in ((silent_port, "broker_connect_timeout"), (_free_port(), "broker_unreachable")):
            with self.subTest(code=code):
                task_id, _ = self.approved(f"silent-key-{code[-8:]}")
                started = time.monotonic()
                report = self.execute(task_id, self.transport_config(port))
                self.assertLess(time.monotonic() - started, 5)
                self.assertEqual((report["state"], report["failure_code"]), ("failed", code), report)
                self.assertEqual(self.claim_states(task_id), ["failed"])
                self.assertEqual(self.operation(task_id, "prepare"), ("failed", "broker_unavailable"))
                self.assertIsNone(self.slot_holder())
        self.assertTrue(accepted)
        self.assertEqual(self.scripted.posts, [])

    def test_unavailable_adapter_outcome_is_refused_not_uncertain(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "09" * 16)
        self.tasks.admit(owner)

        async def scenario() -> None:
            async with MutualTLSBrokerTransport(self.transport_config(_free_port())) as transport:
                adapter = BrokerExecutionAdapter(self.tasks, self.authority, transport, operation_timeout=5)
                with self.assertRaises(BrokerUnavailable):
                    await adapter.execute(owner, "prepare", {})

        self.run_async(scenario())
        self.assertEqual(self.claim_states(task_id), ["failed"])
        self.assertNotIsInstance(BrokerUnavailable("x", "y"), BrokerOutcomeUnknown)


if __name__ == "__main__":
    unittest.main()
