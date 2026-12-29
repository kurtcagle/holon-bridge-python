"""HolonBridge application factory.

Run with::

    python -m holonbridge.server
    # or
    uvicorn holonbridge.server:app --host 127.0.0.1 --port 3031
"""

from __future__ import annotations

import contextlib
import os
from typing import AsyncIterator

from fastapi import FastAPI

from .acting_as import ActingAsStore
from .audit import AuditMiddleware
from .config import BankStore, Settings, get_settings
from .store import make_client
from .cache import RegistryCache
from .conn import resolve_conn
from .focus import FocusStore
from .persona_state import PersonaStore
from .routes import (
    agents as agent_routes,
    audit as audit_routes,
    banks,
    dataset_admin,
    dataset_claim,
    backend_admin,
    catalog as catalog_routes,
    dataset_create,
    dataset_export,
    dataset_snapshot,
    databook_docs,
    delegation,
    events,
    focus,
    fluent,
    fluent_grants as fluent_grant_routes,
    graphs,
    holon_routes,
    identity_admin,
    lifecycle as lifecycle_routes,
    validation_reports as validation_report_routes,
    media,
    named_projections,
    named_queries,
    named_rules,
    persona,
    pipeline,
    portals,
    projection,
    scheduler as scheduler_routes,
    sparql,
    triggers,
    whoami,
    working as working_routes,
)
from .scheduler import AnthropicProposer, Scheduler
from .working_store import WorkingStores

__version__ = "0.1.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @contextlib.asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = settings
        application.state.banks = BankStore(settings)
        application.state.fuseki = make_client(settings.store_kind, timeout=settings.request_timeout)
        application.state.registry = RegistryCache(ttl=settings.named_query_ttl)
        # Per-person persona session state -- see persona_state.py for why
        # this lives here (one per process, keyed by resolved Person)
        # rather than as MCP-layer module state like the dataset/bank
        # overrides.
        application.state.personas = PersonaStore()
        # Per-person saved focus (avatar + optional time) -- see focus.py.
        application.state.focus = FocusStore()
        # Admin act_as impersonation state -- see acting_as.py. Same
        # per-process, held-on-app.state shape as personas above, but
        # deliberately not persisted to disk: a restart should always
        # come back to "acting as no one."
        application.state.acting_as = ActingAsStore()
        # Private on-disk stores beside Fuseki, off unless WORKING_STORE_DIR is set.
        application.state.working = WorkingStores(
            settings.working_store_dir,
            max_open=settings.working_store_max_open,
            max_copy=settings.working_store_max_copy,
            max_total=settings.working_store_max_total,
        )
        # Strong references to background runs. asyncio holds only a weak one,
        # so an unheld task can be collected mid-flight and the run just stops.
        application.state.tasks = set()

        application.state.scheduler = None
        if settings.scheduler_enabled:
            # The scheduler reads its configuration from the admin dataset, not
            # from whatever a caller has selected. Resolved once, at startup.
            admin = resolve_conn(
                settings=settings,
                banks=application.state.banks,
                override=settings.scheduler_dataset,
            )
            # A proposer is only attached when there is a key to use. With
            # none, LLMInvocation tasks record 'deferred' rather than failing.
            proposer = (
                AnthropicProposer(application.state.fuseki)
                if os.getenv("ANTHROPIC_API_KEY")
                else None
            )
            application.state.scheduler = Scheduler(
                application.state.fuseki,
                admin_conn=admin,
                tick_seconds=settings.scheduler_tick_seconds,
                proposer=proposer,
                max_firing_depth=settings.scheduler_max_firing_depth,
            )
            await application.state.scheduler.start()
        try:
            yield
        finally:
            if application.state.scheduler is not None:
                await application.state.scheduler.stop()
            for task in list(application.state.tasks):
                task.cancel()
            await application.state.working.aclose()
            await application.state.fuseki.aclose()

    app = FastAPI(
        title="HolonBridge (Python)",
        version=__version__,
        summary="REST bridge between the Holon Graph Architecture pipeline and a Jena Fuseki backend.",
        lifespan=lifespan,
    )

    # Records mutations, refusals and security reads -- see audit.py.
    app.add_middleware(AuditMiddleware)

    app.include_router(holon_routes.meta_router)
    app.include_router(dataset_admin.router)
    app.include_router(banks.router)
    app.include_router(sparql.router)
    app.include_router(graphs.router)
    app.include_router(holon_routes.router)
    app.include_router(databook_docs.router)
    app.include_router(lifecycle_routes.router)
    app.include_router(events.router)
    app.include_router(fluent.router)
    app.include_router(fluent_grant_routes.router)
    app.include_router(identity_admin.router)
    app.include_router(dataset_claim.router)
    app.include_router(dataset_create.router)
    app.include_router(dataset_snapshot.router)
    app.include_router(backend_admin.router)
    app.include_router(dataset_export.router)
    app.include_router(delegation.router)
    app.include_router(audit_routes.router)
    app.include_router(catalog_routes.router)
    app.include_router(validation_report_routes.router)
    app.include_router(named_queries.router)
    app.include_router(named_projections.router)
    app.include_router(named_rules.router)
    app.include_router(triggers.router)
    app.include_router(portals.router)
    app.include_router(agent_routes.router)
    app.include_router(pipeline.router)
    app.include_router(scheduler_routes.router)
    app.include_router(projection.router)
    app.include_router(persona.router)
    app.include_router(media.router)
    app.include_router(focus.router)
    app.include_router(whoami.router)
    app.include_router(working_routes.router)
    return app


app = create_app()


def main() -> None:  # pragma: no cover
    import logging
    import uvicorn

    # Nothing in this codebase ever called logging.basicConfig() (or set up
    # any handler/level for the holonbridge.* logger hierarchy), so every
    # logging.getLogger(__name__).info(...)/warning(...) call anywhere in
    # this package -- including named_rules.py's own "REPLACE-TRACE"
    # diagnostic logging around the known write_mode=Replace issue -- was
    # silently invisible in a real server run under Python's default root
    # logger level (WARNING, no handler). Confirmed empirically: 301 real
    # Replace-mode firings against a live instance produced zero
    # REPLACE-TRACE lines in server output, including the always-
    # unconditional baseline trace line that has no conditional gating it.
    # This means the existing trace instrumentation -- added specifically
    # to catch this bug -- likely never actually surfaced in a real
    # deployment's logs either. Configurable via HOLONBRIDGE_LOG_LEVEL
    # rather than hardcoded, so an operator can dial it without a code
    # change; defaults to INFO so REPLACE-TRACE and similar diagnostic
    # logging is visible out of the box, matching what a reader of
    # named_rules.py's own docstring would reasonably assume was already
    # happening.
    logging.basicConfig(
        level=os.environ.get("HOLONBRIDGE_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )

    settings = get_settings()
    uvicorn.run(
        "holonbridge.server:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":  # pragma: no cover
    main()
