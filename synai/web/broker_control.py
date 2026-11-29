from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from synai.broker.protocol import BrokerError, TaskClaim
from synai.coding_agent.policies import AutonomyPolicy
from synai.web.app import WebServices
from synai.web.broker_adapter import DisabledBrokerTransport
from synai.web.broker_authority import CoreBrokerAuthority, MAX_RESULT_BYTES
from synai.web.credentials import check_credential_file
from synai.web.database import MetadataDatabase
from synai.web.distributed import DistributedError
from synai.web.task_authority import ExecutionTarget, ProductionTaskAuthority
from synai.web.task_reconciliation import ReconciliationTransport, TaskReconciliationService

_BROKER_IDENTITY_HEX = frozenset("0123456789abcdef")

MAX_EXECUTION_TARGETS = 8


def parse_execution_targets(value: str | None) -> tuple[ExecutionTarget, ...]:
    """Parse operator-configured ``target_id:image_digest:image_profile:resource_profile`` entries."""
    if not value:
        return ()
    entries = value.split(",")
    if len(entries) > MAX_EXECUTION_TARGETS:
        raise ValueError("Core Broker execution target configuration is invalid")
    targets: dict[str, ExecutionTarget] = {}
    for entry in entries:
        fields = entry.strip().split(":")
        if len(fields) != 4:
            raise ValueError("Core Broker execution target configuration is invalid")
        target = ExecutionTarget(*fields)
        try:
            target.validate()
        except DistributedError as exc:
            raise ValueError("Core Broker execution target configuration is invalid") from exc
        if target.target_id in targets:
            raise ValueError("Core Broker execution target configuration is invalid")
        targets[target.target_id] = target
    return tuple(targets.values())


def build_production_task_authority(
    database: MetadataDatabase, config: BrokerControlConfig,
) -> ProductionTaskAuthority | None:
    """Return the persisted SUPERVISED task authority, or ``None`` so production claims fail closed."""
    if not config.execution_targets or config.integration_test_token is not None:
        return None
    return ProductionTaskAuthority(
        database, policy=AutonomyPolicy(),
        targets={target.target_id: target for target in config.execution_targets},
    )


@dataclass(frozen=True)
class BrokerControlConfig:
    enabled: bool
    port: int
    broker_ca_file: Path
    core_cert_file: Path
    core_key_file: Path
    signing_key: bytes
    deployment_id: str
    integration_test_token: str | None = None
    execution_targets: tuple[ExecutionTarget, ...] = ()

    def __post_init__(self) -> None:
        if self.integration_test_token is not None and self.execution_targets:
            # The synthetic integration gate must never share a process with production authority.
            raise ValueError("Core Broker test mode cannot be combined with production execution targets")

    @classmethod
    def from_env(cls) -> BrokerControlConfig | None:
        if os.environ.get("SYNAI_CORE_BROKER_CONTROL") != "1":
            return None
        required = (
            "SYNAI_CORE_BROKER_CA", "SYNAI_CORE_BROKER_CERT",
            "SYNAI_CORE_BROKER_KEY", "SYNAI_CORE_BROKER_SIGNING_KEY",
            "SYNAI_CORE_BROKER_DEPLOYMENT_ID",
        )
        missing = [name for name in required if not os.environ.get(name)]
        if missing:
            raise ValueError("Core Broker control configuration is incomplete: " + ", ".join(missing))
        try:
            signing_key = bytes.fromhex(os.environ["SYNAI_CORE_BROKER_SIGNING_KEY"])
        except ValueError as exc:
            raise ValueError("Core Broker signing key must be hexadecimal") from exc
        selected = cls(
            enabled=True,
            port=int(os.environ.get("SYNAI_CORE_BROKER_PORT", "8767")),
            broker_ca_file=Path(os.environ["SYNAI_CORE_BROKER_CA"]),
            core_cert_file=Path(os.environ["SYNAI_CORE_BROKER_CERT"]),
            core_key_file=Path(os.environ["SYNAI_CORE_BROKER_KEY"]),
            signing_key=signing_key,
            deployment_id=os.environ["SYNAI_CORE_BROKER_DEPLOYMENT_ID"],
            integration_test_token=os.environ.get("SYNAI_CORE_BROKER_TEST_TOKEN")
            if os.environ.get("SYNAI_CORE_BROKER_TEST_MODE") == "1" else None,
            execution_targets=parse_execution_targets(
                os.environ.get("SYNAI_CORE_BROKER_EXECUTION_TARGETS"),
            ),
        )
        if (
            not 1 <= selected.port <= 65535 or len(signing_key) != 32
            or len(selected.deployment_id) != 32
            or any(ch not in "0123456789abcdef" for ch in selected.deployment_id)
        ):
            raise ValueError("Core Broker control configuration is invalid")
        for path, private in (
            (selected.broker_ca_file, False),
            (selected.core_cert_file, False),
            (selected.core_key_file, True),
        ):
            try:
                check_credential_file(path, private=private)
            except ValueError as exc:
                raise ValueError("Core Broker mTLS credential permissions are unsafe") from exc
        return selected


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: dict[str, Any] = Field(max_length=32)
    signature: str = Field(min_length=128, max_length=128, pattern=r"^[a-f0-9]{128}$")


class SnapshotRequest(ClaimRequest):
    grant_token: str = Field(min_length=32, max_length=128)


class ResultRequest(ClaimRequest):
    envelope: dict[str, Any] = Field(max_length=64)


class ClaimOutcomeRequest(ClaimRequest):
    state: Literal["failed", "uncertain"]


class RequestSizeLimitMiddleware:
    def __init__(self, app: Any, maximum: int) -> None:
        self.app = app
        self.maximum = maximum

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        length = next(
            (value.decode("ascii", errors="ignore") for key, value in scope["headers"] if key == b"content-length"),
            None,
        )
        if length is not None:
            try:
                if int(length) < 0 or int(length) > self.maximum:
                    raise ValueError
            except ValueError:
                await JSONResponse(
                    status_code=413,
                    content={"error": {"code": "request_too_large", "message": "Core Broker request exceeds its size limit."}},
                )(scope, receive, send)
                return
        chunks: list[dict[str, Any]] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            size += len(message.get("body", b""))
            if size > self.maximum:
                await JSONResponse(
                    status_code=413,
                    content={"error": {"code": "request_too_large", "message": "Core Broker request exceeds its size limit."}},
                )(scope, receive, send)
                return
            chunks.append(message)
            if not message.get("more_body", False):
                break
        position = 0

        async def replay() -> dict[str, Any]:
            nonlocal position
            if position < len(chunks):
                message = chunks[position]
                position += 1
                return message
            return {"type": "http.disconnect"}

        await self.app(scope, replay, send)


def create_broker_control_app(
    web_app: FastAPI,
    config: BrokerControlConfig,
    *,
    reconciliation_transport: ReconciliationTransport | None = None,
    broker_identity: str | None = None,
    allow_reconciliation_removal: bool = False,
) -> FastAPI:
    """Build the Core Broker control listener and wire operator reconciliation into ``web_app``.

    The operator reconciliation routes share this listener's production task authority. While
    production Broker readiness is NO-GO the launcher supplies no Broker transport: operators can
    inspect uncertain tasks and audits, but fresh Broker evidence is refused as unqualified and
    the execution slot stays held. A transport (with the pinned Broker leaf identity and, for
    allocation removal, an explicit separate authorization) is injected only by code that has
    qualified the Broker host; the Phase 13F-C mTLS transport is not reachable from here. An
    injected transport is owned by the web services and closed on their shutdown.
    """
    if (reconciliation_transport is None) != (broker_identity is None):
        raise ValueError("A reconciliation transport requires exactly one pinned Broker identity")
    if broker_identity is not None and (
        len(broker_identity) != 64 or not set(broker_identity) <= _BROKER_IDENTITY_HEX
    ):
        raise ValueError("Broker identity must be a SHA-256 certificate fingerprint")
    if allow_reconciliation_removal and reconciliation_transport is None:
        raise ValueError("Broker allocation removal requires a reconciliation transport")
    app = FastAPI(
        title="SynAI Core Broker Control", version="1",
        docs_url=None, redoc_url=None, openapi_url=None,
    )
    app.add_middleware(RequestSizeLimitMiddleware, maximum=10 * 1024 * 1024)

    def authority() -> tuple[CoreBrokerAuthority, WebServices]:
        services: WebServices = web_app.state.services
        if not services.ready or services.snapshots is None:
            raise DistributedError("core_not_ready", "Core task authority is not ready.", 503)
        cached = getattr(app.state, "authority", None)
        if cached is None:
            production = build_production_task_authority(services.database, config)
            cached = CoreBrokerAuthority(
                services.database, services.snapshots, config.signing_key,
                deployment_id=config.deployment_id,
                integration_test_token=config.integration_test_token,
                production_authority=production,
            )
            app.state.production_authority = production
            app.state.authority = cached
        return cached, services

    def build_reconciliation() -> TaskReconciliationService | None:
        broker_authority, _ = authority()
        production = broker_authority.production_authority
        if production is None:
            # Integration test mode or no execution targets: no production task can be reconciled.
            return None
        return TaskReconciliationService(
            production, broker_authority, reconciliation_transport or DisabledBrokerTransport(),
            broker_identity=broker_identity, allow_removal=allow_reconciliation_removal,
        )

    web_app.state.services.task_reconciliation_builder = build_reconciliation
    web_app.state.services.reconciliation_transport = reconciliation_transport

    @app.exception_handler(DistributedError)
    async def distributed_error(_: Request, exc: DistributedError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.public_message}},
        )

    @app.exception_handler(BrokerError)
    async def broker_error(_: Request, exc: BrokerError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.public_message}},
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "request_invalid", "message": "Core Broker control request is invalid."}},
        )

    @app.middleware("http")
    async def require_tls(request: Request, call_next: Any) -> Any:
        if request.scope.get("scheme") != "https":
            return JSONResponse(
                status_code=426,
                content={"error": {"code": "mtls_required", "message": "Core Broker control requires mutually authenticated TLS."}},
            )
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "alive"}

    @app.post("/v1/claims/validate")
    async def validate_claim(body: ClaimRequest) -> dict[str, bool]:
        service, _ = authority()
        claim = TaskClaim.from_dict(body.claim)
        return {"authorized": service.validate_live_claim(claim, body.signature)}

    @app.post("/v1/claims/running")
    async def mark_running(body: ClaimRequest) -> dict[str, str]:
        service, _ = authority()
        claim = TaskClaim.from_dict(body.claim)
        service.mark_operation_running(claim, body.signature)
        return {"state": "running"}

    @app.post("/v1/claims/outcome")
    async def record_outcome(body: ClaimOutcomeRequest) -> dict[str, str]:
        service, _ = authority()
        claim = TaskClaim.from_dict(body.claim)
        service.record_operation_state(claim, body.signature, body.state)
        return {"state": body.state}

    @app.post("/v1/snapshots/retrieve")
    async def retrieve_snapshot(body: SnapshotRequest) -> dict[str, Any]:
        service, _ = authority()
        claim = TaskClaim.from_dict(body.claim)
        manifest, files = service.fetch_exact_snapshot(
            claim, body.signature, body.grant_token,
        )
        import base64
        return {
            "manifest": manifest,
            "files": {path: base64.b64encode(data).decode("ascii") for path, data in files.items()},
        }

    @app.post("/v1/results")
    async def record_result(body: ResultRequest) -> dict[str, Any]:
        if len(body.model_dump_json().encode("utf-8")) > MAX_RESULT_BYTES:
            raise DistributedError("broker_result_invalid", "Broker result exceeds its Core limit.", 413)
        service, _ = authority()
        claim = TaskClaim.from_dict(body.claim)
        return service.validate_and_record_result(claim, body.signature, body.envelope)

    app.state.web_app = web_app
    app.state.config = config
    return app
