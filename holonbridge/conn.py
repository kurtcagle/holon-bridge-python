"""Per-request connection state.

The Node bridge consolidated a bag of getters into a single ``req.conn``;
this is the same idea. Every handler resolves one ``Conn`` at the top and
passes it down, so dataset overrides can never leak past a route that
forgot to check a header.

The graph naming convention is ``urn:{dataset}:{role}`` -- or, for a
dataset a bank has explicitly opted in via ``bankScopedDatasets``,
``urn:{bank}:{dataset}:{role}``. Keeping it in one place is what stops the
``urn:data:*`` drift that made the SHACL gate unarmable on datasets whose
shapes lived under the wrong prefix; the bank segment is opt-in per
dataset for the same reason -- flipping it unconditionally for every bank
would silently break every dataset that has not actually been rewritten
onto the new convention, which as of 2026-07-29 is every dataset except
worldtest.

CHANGED 2026-08-15: added persona_user_graph / persona_graph /
persona_for_graph. An early two-persona proof-of-concept needed a graph per
(persona, role, user) -- one level deeper than ``scoped`` goes -- and it
was built by hand against a live dataset before this method existed to
build it correctly. These three methods are that convention made into
code, so nothing constructs ``urn:{dataset}:persona:...`` as a raw string
anywhere else. See the ACL architecture DataBook for why the shape looks
like this.

CHANGED 2026-08-17: added person_slug. persona_user_graph's ``user``
argument is a short local slug (``"kurt"``), and its own validation
rejects colons -- which a resolved Person IRI (``urn:example:person:
kurt``, what Animus.person actually holds) is full of. Every caller
sitting on Animus.person needs this derivation before it can name that
person's persona-user graph; centralised here for the same reason the
three methods above are, rather than every caller re-deriving it slightly
differently.

CHANGED 2026-08-25: added person_iri / role_iri. The identity_admin
routes (create_person, assign_persona) needed to build a Person IRI and a
Role IRI from a short slug -- the exact inverse of person_slug, and the
general form of what acl.py's ``_admin_role`` already derives by hand for
the one built-in role. Same reasoning as persona_graph et al.: better one
place building these than a second admin-only convention growing beside
the persona one.

CHANGED 2026-08-26: added three graph roles for the named-trigger feature
-- ``named-triggers`` (the trigger registry itself, sibling to
``named-queries``/``named-rules``), ``trigger-log`` (per-(trigger, focus)
firing ledger -- edge-detection bookkeeping, not domain state), and
``candidates`` (staged ``holon:CandidateStatus`` proposals awaiting
review, distinct from ``urn:scheduler:quarantine`` -- that graph holds
proposals that *failed* SHACL validation; this one holds proposals that
passed validation but are held for a human decision before touching
ground truth). See holonbridge/triggers.py's module docstring for the
full design.

CHANGED 2026-09-16: added ``named-projections`` for the Named Projection
feature -- a registry of ``hb:NamedProjection`` entries, each pairing a
named query with a prompt template. Deliberately not named
``projections`` (already reserved by the unrelated Projection-Hook
change-delivery feature) or ``projection-log`` -- see
holonbridge/named_projections.py's module docstring.

CHANGED 2026-11-13: added ``portals``, the registry of ``hb:Portal`` entries (see
holonbridge/portal.py).

CHANGED 2026-09-30: added the ``shacl-context`` graph role and the
``validation_context_graphs`` property, for context-aware SHACL validation.
Jena's SHACL service validates one flat graph, so a shape that needs to see
the ontology (a SPARQL constraint over a property *classified* there, or a
``sh:class`` check against a class declared there) is either vacuous or
wrong when the data graph is validated alone. ``shacl-context`` is the second
shapes graph, holding only shapes that need that context; it is validated
against the target *merged with* ``validation_context_graphs``. The
ordinary ``shacl`` graph is unchanged and still validated against the
target alone. See holonbridge/shacl.py for the mechanism.

CHANGED 2026-11-01: added ``agents`` (the registry of ``hb:AgentEndpoint``
entries: where the bridge may send a task, and how it authenticates) and
``agent-calls`` (the ledger of ``hb:AgentCall`` entries: every task sent, on
whose authority, and what came back). Two graphs rather than one because they
are granted differently -- registering an endpoint is an administrative act,
placing a call is an operational one -- and because the ledger holds request
bodies, which contain graph data and so want the narrower read audience. See
holonbridge/agents/__init__.py.

CHANGED 2026-10-21: added the ``taxonomy`` graph role and made it a second
validation context graph beside the ontology. A shape that checks a value
against a controlled vocabulary (``sh:class skos:Concept``, scheme
membership, a ``sh:node`` into a concept shape) has the same problem as one
that needs the ontology: validated against the data graph alone it either
cannot see the concept or reports a false violation. Taxonomies are kept in
their own graph, not the ontology graph, because they change at a different
rate and are edited by different people, so they can be granted, versioned
and replaced independently of the ontology. Like the ontology, the taxonomy
is read-only context -- merged into a scratch copy, never written to -- and
is chosen by the dataset, never by a request. A dataset with no taxonomy
graph is unaffected (``ADD SILENT`` of an absent graph is a no-op).

CHANGED 2026-12-02: added the ``catalog`` graph role and ``holon_graph``. The
holon catalog (see holonbridge/holon_catalog.py) declares holons and the
top-level named graphs that make up each one's content, several per role.
``catalog`` is a dataset-level role like ``audit``: unscoped (never persona-
scoped, because the persona overlay suppresses a lower-ranked graph's triples
per predicate, which would silently hide a holon's graph pointers) and writable
by administrators and the bridge only. ``holon_graph`` is the only place a
holon's own graph IRIs are minted. They derive from the holon IRI and carry no
dataset or bank segment, so a holon's graphs survive a rename or a move between
datasets, and the bank-scoping opt-in cannot orphan them. Nothing parses
ownership back out of such an IRI: the catalog is the source of truth.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .config import Bank, BankStore, Settings

DATASET_OVERRIDE_HEADER: Final = "x-dataset-override"

#: Canonical per-dataset graph roles.
GRAPH_ROLES: Final = (
    "holons",
    "catalog",
    "ontology",
    "events",
    "scene",
    "shacl",
    "shacl-context",
    "taxonomy",
    "named-queries",
    "named-projections",
    "named-rules",
    "named-triggers",
    "portals",
    "trigger-log",
    "validation-reports",
    "candidates",
    "agents",
    "agent-calls",
    "pipelines",
    "messages",
    "inbox",
    "projections",
    "projection-log",
    "sequences",
    "meta",
)

#: Roles a holon's own graphs can play. Singular, unlike the dataset-wide roles
#: above, because a holon may own several graphs per role. ``fluent`` is state
#: history; for a holon whose history still lives in the events graph it
#: resolves to the same graph as ``event`` (see holon_catalog.LEGACY_ROLE).
#: ``report`` is where stored SHACL validation reports for the holon's data go
#: (see ``validation_report``); for the implicit root it is the dataset-wide
#: ``urn:{dataset}:validation-reports`` graph.
#: ``evidence`` holds what has arrived from outside and not been vetted: the
#: receipt, and draft claims read from it. It is opt-in, has no dataset-wide
#: counterpart, and is never part of what a holon query reads by default (see
#: ``holon_catalog.HolonGraphs.default_graphs``).
HOLON_ROLES: Final = (
    "shape", "scene", "event", "fluent", "named-query", "reactor", "report", "evidence"
)

#: Prefix of every catalogued holon's IRI: ``urn:holon:{slug}-{uuid}``.
HOLON_IRI_PREFIX: Final = "urn:holon:"

_IRI_UNSAFE: Final = "<> \"{}|^`"


@dataclass(frozen=True)
class Conn:
    """Everything a handler needs to reach the backend for this request."""

    base_url: str
    dataset: str
    overridden: bool
    bank_name: str
    token: str | None = None
    bank_scoped_datasets: frozenset[str] = frozenset()
    # Which store the endpoints below address: "fuseki" (default) or "fluree".
    store_kind: str = "fuseki"
    # Fluree only: end-user identity forwarded per request (``fluree-identity``)
    # and an optional ``fluree-policy-class``. Ignored by Fuseki.
    identity: str | None = None
    policy_class: str | None = None

    # --- endpoint construction -------------------------------------------------

    @property
    def _fluree(self) -> bool:
        return self.store_kind == "fluree"

    @property
    def query_endpoint(self) -> str:
        if self._fluree:
            return f"{self.base_url}/v1/fluree/query/{self.dataset}"
        return f"{self.base_url}/{self.dataset}/query"

    @property
    def update_endpoint(self) -> str:
        if self._fluree:
            return f"{self.base_url}/v1/fluree/update/{self.dataset}"
        return f"{self.base_url}/{self.dataset}/update"

    @property
    def gsp_endpoint(self) -> str:
        if self._fluree:
            return f"{self.base_url}/v1/fluree/data/{self.dataset}"
        return f"{self.base_url}/{self.dataset}/data"

    @property
    def shacl_endpoint(self) -> str:
        return f"{self.base_url}/{self.dataset}/shacl"

    # --- graph naming ----------------------------------------------------------

    @property
    def _bank_scoped(self) -> bool:
        """Whether this dataset has actually been rewritten onto the
        urn:{bank}:{dataset}:{role} convention, per this bank's own
        bankScopedDatasets list. Never inferred from the graph's contents --
        see the module docstring for why."""
        return self.dataset in self.bank_scoped_datasets

    def _prefix(self) -> str:
        if self._bank_scoped:
            return f"urn:{self.bank_name}:{self.dataset}"
        return f"urn:{self.dataset}"

    def graph(self, role: str) -> str:
        """Return the canonical graph IRI for a role in this dataset."""
        if role not in GRAPH_ROLES:
            raise ValueError(
                f"unknown graph role {role!r}; expected one of {', '.join(GRAPH_ROLES)}"
            )
        return f"{self._prefix()}:{role}"

    def scoped(self, role: str, key: str) -> str:
        """A per-artefact graph under a role: ``urn:{dataset}:{role}:{key}``,
        or ``urn:{bank}:{dataset}:{role}:{key}`` once this dataset has opted
        into the bank-scoped convention.

        Used where one graph per artefact beats one graph holding many --
        a pipeline manifest, for instance, which is far easier to replace,
        drop, and reason about on its own.
        """
        if role not in GRAPH_ROLES:
            raise ValueError(f"unknown graph role {role!r}")
        if not key or any(ch in key for ch in _IRI_UNSAFE):
            raise ValueError(f"{key!r} cannot be used in a graph IRI")
        singular = role[:-1] if role.endswith("s") else role
        return f"{self._prefix()}:{singular}:{key}"

    def holon_graph(self, holon_iri: str, role: str, ordinal: int) -> str:
        """The IRI of a catalogued holon's ``ordinal``-th graph for ``role``:
        ``{holon_iri}:g:{role}:{ordinal}``.

        Deliberately independent of this dataset and bank -- see the module
        docstring -- so it is a method here only to keep every graph IRI minted
        in one place. ``holon_iri`` must be a catalogued-holon IRI
        (``urn:holon:...``), ``role`` one of ``HOLON_ROLES``, ``ordinal`` a
        positive integer (ordinals are never reused, even after a graph is
        retired). The result is never parsed back: ownership comes from the
        catalog.
        """
        if role not in HOLON_ROLES:
            raise ValueError(
                f"unknown holon graph role {role!r}; expected one of {', '.join(HOLON_ROLES)}"
            )
        if not holon_iri.startswith(HOLON_IRI_PREFIX) or any(ch in holon_iri for ch in _IRI_UNSAFE):
            raise ValueError(f"{holon_iri!r} is not a catalogued holon IRI")
        if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 1:
            raise ValueError(f"ordinal must be a positive integer, got {ordinal!r}")
        return f"{holon_iri}:g:{role}:{ordinal}"

    def persona_user_graph(self, persona: str, role: str, user: str) -> str:
        """Graph IRI for one persona's per-(role, user) scope:
        ``urn:{dataset}:persona:{persona}:user:{user}:{role}``.

        ``user`` is a real person's internal userId, or the reserved literal
        ``"public"`` for that persona's own curated common-knowledge graph
        -- ``public`` is not a real user, see the ACL architecture DataBook.
        This is a short local slug (``"kurt"``), never a full Person IRI --
        see ``person_slug`` if what you have is ``Animus.person``.
        ``role`` is one of ``GRAPH_ROLES``, same as everywhere else; in
        practice this is almost always ``"holons"``.
        """
        if role not in GRAPH_ROLES:
            raise ValueError(f"unknown graph role {role!r}")
        for part, label in (("persona", persona), ("user", user)):
            if not label or any(ch in label for ch in _IRI_UNSAFE + ":"):
                raise ValueError(f"{part} {label!r} cannot be used in a graph IRI")
        return f"{self._prefix()}:persona:{persona}:user:{user}:{role}"

    def persona_graph(self, persona: str) -> str:
        """The org-tier ``holon:Persona`` resource IRI itself, e.g.
        ``urn:{dataset}:persona:assistant`` -- distinct from
        ``persona_user_graph``, which names a *graph*, not this holon."""
        if not persona or any(ch in persona for ch in _IRI_UNSAFE + ":"):
            raise ValueError(f"persona {persona!r} cannot be used in a graph IRI")
        return f"{self._prefix()}:persona:{persona}"

    def persona_for_graph(self, graph_iri: str) -> str | None:
        """Inverse of ``persona_user_graph``: given any graph IRI, the
        Persona resource IRI that owns it, or ``None`` if the graph is
        outside the persona/user scheme entirely (org ground truth,
        ``ontology``, ``shacl``, and so on all correctly return ``None`` --
        those are not persona-gated; see the ACL architecture DataBook).
        """
        prefix = f"{self._prefix()}:persona:"
        if not graph_iri.startswith(prefix):
            return None
        remainder = graph_iri[len(prefix):]
        persona, _, _rest = remainder.partition(":")
        if not persona:
            return None
        return self.persona_graph(persona)

    @staticmethod
    def person_slug(person_iri: str) -> str:
        """The local user-slug segment of a Person IRI -- what
        ``persona_user_graph``'s ``user`` argument actually expects, e.g.
        ``urn:example:person:kurt`` -> ``"kurt"``. A full Person IRI is
        never itself a valid ``user`` argument: it contains colons, which
        ``persona_user_graph``'s own validation rejects. Takes the
        trailing colon-separated segment regardless of bank-scoping -- a
        Person IRI's own local segment is always last, whatever dataset
        (and possible bank) prefix comes before it. Static because it
        needs no dataset/bank context of its own -- it only parses the
        IRI it's given.
        """
        return person_iri.rsplit(":", 1)[-1]

    def person_iri(self, slug: str) -> str:
        """The canonical Person IRI for a local slug, e.g. ``"kurt"`` ->
        ``"urn:{dataset}:person:kurt"`` (or bank-scoped). The inverse of
        ``person_slug`` for the common case of building rather than
        parsing one -- used by the identity_admin routes so a Person IRI
        is never hand-built as a raw string there either.
        """
        if not slug or any(ch in slug for ch in _IRI_UNSAFE + ":"):
            raise ValueError(f"slug {slug!r} cannot be used in a Person IRI")
        return f"{self._prefix()}:person:{slug}"

    def role_iri(self, slug: str) -> str:
        """The canonical Role IRI for a local slug, e.g. ``"admin"`` ->
        ``"urn:{dataset}:role:admin"`` (or bank-scoped) -- the general
        form of what ``acl.py``'s ``_admin_role`` already derives by hand
        for the one built-in role, now available for any role a caller
        wants to grant via identity_admin's create_person.
        """
        if not slug or any(ch in slug for ch in _IRI_UNSAFE + ":"):
            raise ValueError(f"slug {slug!r} cannot be used in a Role IRI")
        return f"{self._prefix()}:role:{slug}"

    @property
    def holons_graph(self) -> str:
        return self.graph("holons")

    @property
    def catalog_graph(self) -> str:
        """The holon catalog: which holons exist and which graphs each owns or
        references. Unscoped; writable by administrators and the bridge only."""
        return self.graph("catalog")

    @property
    def implicit_root_holon(self) -> str:
        """The holon a dataset with no catalog entries is treated as: one
        holon whose graphs are today's dataset-wide ones. Never written to the
        catalog; a name for "everything not catalogued"."""
        return f"{self._prefix()}:holon:root"

    @property
    def ontology_graph(self) -> str:
        return self.graph("ontology")

    @property
    def shapes_graph(self) -> str:
        return self.graph("shacl")

    @property
    def context_shapes_graph(self) -> str:
        """The second shapes graph: shapes that only make sense with the
        ontology visible alongside the data. Optional -- a dataset with no
        content here is validated exactly as before."""
        return self.graph("shacl-context")

    @property
    def validation_context_graphs(self) -> tuple[str, ...]:
        """Graphs merged into the validation target when the context shapes
        graph is run. Read-only context: their content is added to a scratch
        copy and never written to.

        Deliberately just the two read-only reference graphs: the ontology
        and the taxonomy (controlled vocabularies). Validating the union of
        every graph in the dataset adds noise (materialised projection graphs
        hold direct values the shapes do not govern) and pulls in graphs a
        caller may not be entitled to read. Derived from the dataset, never
        taken from a request, for the same reason.

        The taxonomy graph is optional. A dataset that has none is unaffected:
        the context is merged with ``ADD SILENT``, so an absent graph is a
        no-op.
        """
        return (self.ontology_graph, self.taxonomy_graph)

    @property
    def taxonomy_graph(self) -> str:
        """Controlled vocabularies (SKOS concept schemes and the like), kept
        apart from the ontology so they can change, be versioned and be
        granted separately. Optional -- a dataset with no content here
        behaves exactly as before."""
        return self.graph("taxonomy")

    @property
    def scene_graph(self) -> str:
        return self.graph("scene")

    def describe(self) -> dict[str, object]:
        return {
            "bank": self.bank_name,
            "url": self.base_url,
            "dataset": self.dataset,
            "overridden": self.overridden,
            "graphs": {role: self.graph(role) for role in GRAPH_ROLES},
        }


def resolve_conn(
    *,
    settings: Settings,
    banks: BankStore,
    override: str | None = None,
    bank_name: str | None = None,
) -> Conn:
    """Build the ``Conn`` for one request.

    ``override`` is the ``X-Dataset-Override`` header value: it retargets the
    dataset only, never the server. Anything that refreshes process-global
    state must check ``conn.overridden`` before running.
    """

    bank: Bank = banks.get(bank_name) if bank_name else banks.active

    dataset = bank.dataset
    overridden = False
    if override and settings.allow_dataset_override:
        candidate = override.strip()
        if candidate and candidate != dataset:
            _assert_safe_dataset(candidate)
            dataset = candidate
            overridden = True

    return Conn(
        base_url=bank.url,
        dataset=dataset,
        overridden=overridden,
        bank_name=bank.name,
        token=bank.auth_token,
        bank_scoped_datasets=bank.bank_scoped_datasets,
        store_kind=settings.store_kind,
    )


def _assert_safe_dataset(name: str) -> None:
    """Reject dataset names that could escape the path segment."""
    if not name or len(name) > 128:
        raise ValueError("dataset name must be 1-128 characters")
    if not all(ch.isalnum() or ch in "-_." for ch in name):
        raise ValueError(
            "dataset name may contain only letters, digits, hyphen, underscore, dot"
        )
