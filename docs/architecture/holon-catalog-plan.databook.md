---
id: https://w3id.org/databook/holon-bridge-python-holon-catalog-plan
title: "Holon Catalog — Implementation Plan for holon-bridge-python"
type: databook
version: 0.12.0
created: 2026-12-01
updated: 2026-12-03
author:
  - name: Kurt Cagle
    role: orchestrator
  - name: Claude Sonnet 5.5
    role: transformer
description: >
  Plan for adding a holon catalog to holon-bridge-python: per-holon graph sets
  (several top-level named graphs per role), explicit inheritance from shared
  graphs, bridge-minted holon identity, and holon-level configuration defaults.
  Based on a read of the repository at b6b3dfd (PR #113). Web apps (Holon
  Navigator, admin screens) and Core-spec wording are out of scope.
status: phases-1-5-6a-6b-6c-6d-7-8-implemented
---

# Holon Catalog — Implementation Plan

## 1. What is being built

A **holon catalog**: one unscoped graph per dataset that declares each
catalogued holon and the top-level named graphs that make up its content.

- A holon owns *N* graphs per role (shape, scene, event, named-query, reactor).
  Added later: `evidence`, for what has arrived and not been vetted. It is opt-in,
  and a holon query reads it only when it names the graph.
- A holon may **reference** graphs it does not own (ontology, taxonomy, a
  parent's shapes) through explicit, ordered edges. Nothing is inherited
  implicitly.
- The bridge mints identity (`slug` + GUID). Graph IRIs derive from the holon
  IRI and carry no dataset or bank segment.
- A holon can carry its own configuration defaults ("home" configuration).
- A dataset with no catalog behaves exactly as it does today.

Terminology: **catalog**, never "registry" (that word is reserved for the Core
sense, an agreed entity graph in scope for a holarchy).

## 2. What the code looks like today

| Area | Finding | Consequence |
|---|---|---|
| `conn.py` | `GRAPH_ROLES` holds 23 dataset-wide roles. `graph(role)` is the single place IRIs are built; `scoped()` (role + key) and `persona_user_graph()` already give two finer levels. | Add a fourth level here, nowhere else. |
| Call sites | About 60 modules use the role accessors. Heaviest: `routes/identity_admin.py` (32), `lifecycle.py` (14), `routes/agents.py` (13), `holon.py` (13), `routes/lifecycle.py` (12), `routes/delegation.py` (12), `triggers.py` (11), `fluent.py` (11). | Most of these are dataset-level concerns (identity, agents, delegation, audit) and stay untouched. Only the holon-content roles move. |
| `holon.py` | `get_holon` takes a resolved `scope: list[ScopedGraph]`, but `as_of_query`, `_list_mode_fluents` and `_boundary_shapes` hard-code `conn.holons_graph`, `conn.graph("events")`, `conn.ontology_graph`, `conn.shapes_graph`. | The scope list is the insertion point. The three hard-coded queries take graph lists. |
| `persona_scope.py` | `resolve_scope_graphs` returns a rank-ordered list (user-private, persona-public, ground truth) for `holons` and `scene` only. `build_state_query` suppresses a lower-ranked triple when a higher-ranked graph asserts the same predicate. | Generalises naturally to own-graphs then referenced-graphs. The per-predicate suppression is also why the catalog must **not** live in a persona-scoped role. |
| `acl.py` | Grants are graph-level triples in the `holons` graph (`<graph> holon:grantsWrite <person>`, `grantsReplace`). `check_read` gates only persona graphs; any non-persona graph is treated as ground truth and is always readable. Ownership of a private space is parsed from the IRI (`private_space_owner`, `persona_for_graph`, `is_scratch_graph`). The audit graph is a special case (`audit.is_audit_graph`, derived from the holons graph IRI). | Holon ownership must come from a catalog lookup, not IRI parsing. The audit graph shows the pattern for a bridge-written-only graph and for deriving a sibling graph IRI without changing 23 call sites. |
| `ingest.write_turtle_to_graph` | ACL check, structural check, SHACL (defaults to `conn.shapes_graph`), write, all under `write_lock.for_conn(conn)`. | Default shapes resolve through the owner. The lock key needs a finer variant. |
| `write_lock.py` | The docstring says "per-target", but the key is `(base_url, dataset)`. | A holon-scoped lock key shrinks the collision domain. |
| Fluent path | `fluent.py`, `fluent_transaction.py` and `routes/fluent.py` hard-wire `events`, `scene` and `sequences` (ACL is checked over all three) and read shapes from `conn.shapes_graph`. Fluent history lives in the events graph as `hevt:StateAssertion`; current values in `scene`. | There is no separate fluent graph today. See decision D8. |
| `shacl.py` | Context validation merges `ontology` and `taxonomy` into a scratch copy (`validation_context_graphs`). Graph-crossing `sh:SPARQLConstraint`s are rejected loudly. | Reuse the merge mechanism for referenced graphs. Keep the rejection. |
| `snapshot.py`, `export.py` | `named_graphs()` enumerates every graph in the dataset. | Holon export and snapshot need a catalog-driven filter. |
| `create_holon` (`POST /holon`) | A DataBook push into a caller-named graph. It does not mint identity. | Catalog creation is a new operation. `POST /holon` keeps working and gains role-based target resolution. |
| `cache.py` | `RegistryCache`, keyed `(url, dataset, kind)`, 60 s TTL, `invalidate()`. | Reuse with `kind="catalog"`. |
| `dataset_create.py` | `BUNDLED_SHAPES = ("identity.ttl", "delegation.ttl", "fluent.ttl")` are installed into new datasets. | Add `catalog.ttl`. |
| Tests | `tests/_rdfstore.py` is an in-memory rdflib `Dataset` (`default_union=True`) with `IdentityStub` knobs (`admin`, `write_grant`, `denied_write_graphs`). `@pytest.mark.jena` and `@pytest.mark.fluree` lanes exist. `test_bank_scoped_graphs.py` pins the "no opt-in means byte-identical" promise. | The catalog tests can run without a live store. Copy the compatibility-promise test. |

## 3. Decisions to settle before coding

| # | Decision | Recommendation |
|---|---|---|
| D1 | Identity | Holon IRI `urn:holon:{slug}-{uuid4}`; `slug` is `[a-z0-9-]+`, unique per dataset, kept as `holon:slug` and resolvable by lookup. Graph IRI `{holonIRI}:g:{role}:{n}`. No colons inside slug or GUID, since several helpers split on `:`. Ownership is never parsed from an IRI. |
| D2 | Catalog location | New unscoped `catalog` role. Writable by the bridge and admins only, modelled on `audit.is_audit_graph`. Its IRI is derived from the holons graph IRI the way `audit_graph()` is, so the 23 `check_write`/`check_replace` call sites keep their signatures. |
| D3 | Vocabulary | Assert one direction only (holon to graph); derive the inverse at query time. Role-specific predicates; graph metadata (order, status) on the graph resource. See section 4. |
| D4 | Inheritance | Ordered `holon:references` entries naming a graph and the role it is inherited as. Resolution order: own graphs first, then references in declared order. No automatic walk up `isPartOf`. Cycles are rejected by SHACL. |
| D5 | Configuration order | Explicit request, then the holon's own config, then explicitly referenced parents, then dataset (bank config and env), then bridge defaults. Config may select among options the caller already has; it never grants. |
| D6 | Persona overlay | v1: persona tiers keep applying to the dataset-level `holons`/`scene` graphs (the implicit root holon). Catalogued sub-holons resolve in the ground-truth tier. Revisit once there is a concrete need. |
| D7 | Read gating | Default keeps parity: non-persona graphs stay readable. Phase 5 adds an opt-in: a holon marked `holon:readAccess holon:Restricted` is readable only by an administrator, a person it names with `holon:grantsRead`, or a holder of a read delegation naming the graph. |
| D8 | Fluent graph | Split the **role** now and the **storage** later, per holon. Fluent history (`hevt:StateAssertion` entries) is addressed through a `fluent` role from Phase 4 onwards. A holon may declare the same graph under both the `fluent` and `event` roles, so existing holons keep resolving to the events graph with no data move. New holons get separate fluent and event graphs by default. Migrating an existing holon is a per-holon move of triples plus a catalog edit, with no code change. The `hevt:StateAssertion` IRIs do not change; only their placement does. The scene graph stays the materialised current value, and history is primary. Reasons for the split: the event log is optional and prunable, carries request payloads that want a narrower read audience, and should not hold state history that as-of reads depend on. |

## 4. Catalog vocabulary and shape

The shape below was run through pySHACL against a good catalog, a catalog with a
double-owned graph, and one with a bad slug and a missing scene graph. It
conforms, fires "at most one holon" twice, and fires the slug and scene-graph
messages, as intended. Every constraint is local to the catalog graph, so it is
not affected by the flat-graph SPARQLConstraint limitation.

```turtle {id="catalog-example" label="Example catalog entries"}
@prefix holon: <https://w3id.org/holon/> .
@prefix rdfs:  <http://www.w3.org/2000/01/rdf-schema#> .

<urn:holon:todo-3f9a1c2e> a holon:CatalogEntry ;
  rdfs:label "My To-Do Holon" ;
  holon:slug "todo" ;
  holon:hasSceneGraph <urn:holon:todo-3f9a1c2e:g:scene:1> ;
  holon:hasShapeGraph <urn:holon:todo-3f9a1c2e:g:shape:1>,
                      <urn:holon:todo-3f9a1c2e:g:shape:2> .

<urn:holon:notes-77b0d4aa> a holon:CatalogEntry ;
  holon:slug "notes" ;
  holon:hasSceneGraph <urn:holon:notes-77b0d4aa:g:scene:1> .
```

```turtle {id="catalog-shapes" label="catalog.ttl (bundled shape, as shipped in Phase 1)"}
@prefix holon: <https://w3id.org/holon/> .
@prefix rdfs:  <http://www.w3.org/2000/01/rdf-schema#> .
@prefix sh:    <http://www.w3.org/ns/shacl#> .
@prefix xsd:   <http://www.w3.org/2001/XMLSchema#> .
@prefix owl:   <http://www.w3.org/2002/07/owl#> .

<urn:holon:catalog-shapes> a owl:Ontology ;
    sh:declare [ sh:prefix "holon" ; sh:namespace "https://w3id.org/holon/"^^xsd:anyURI ] .

holon:CatalogEntryShape a sh:NodeShape ;
    rdfs:comment "A catalogued holon: one slug, at least one scene graph, and no graph shared with another holon."@en ;
    sh:targetClass holon:CatalogEntry ;
    sh:property [
        sh:path holon:slug ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:datatype xsd:string ;
        sh:pattern "^[a-z0-9]+(-[a-z0-9]+)*$" ;
        sh:message "a catalogued holon needs exactly one slug of lowercase letters, digits and single hyphens"@en
    ] ;
    sh:property [
        sh:path holon:hasSceneGraph ;
        sh:minCount 1 ;
        sh:message "a catalogued holon needs at least one scene graph"@en
    ] ;
    sh:sparql [
        a sh:SPARQLConstraint ;
        sh:prefixes <urn:holon:catalog-shapes> ;
        sh:message "a graph may be owned by at most one holon"@en ;
        sh:select """
            SELECT $this ?value WHERE {
                $this (holon:hasShapeGraph|holon:hasSceneGraph|holon:hasEventGraph|holon:hasFluentGraph|holon:hasNamedQueryGraph|holon:hasReactorGraph) ?value .
                ?other (holon:hasShapeGraph|holon:hasSceneGraph|holon:hasEventGraph|holon:hasFluentGraph|holon:hasNamedQueryGraph|holon:hasReactorGraph) ?value .
                FILTER (?other != $this)
            }"""
    ] .

holon:HolonGraphShape a sh:NodeShape ;
    rdfs:comment "A graph a catalogued holon owns: a positive order and an active/retired status."@en ;
    sh:targetClass holon:HolonGraph ;
    sh:property [
        sh:path holon:graphOrder ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:datatype xsd:integer ;
        sh:minInclusive 1
    ] ;
    sh:property [
        sh:path holon:graphStatus ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:in ( "active" "retired" )
    ] .

holon:GraphReferenceShape a sh:NodeShape ;
    rdfs:comment "An explicit inheritance edge: which graph, inherited as which role, in what order."@en ;
    sh:targetClass holon:GraphReference ;
    sh:property [
        sh:path holon:referencedGraph ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:nodeKind sh:IRI
    ] ;
    sh:property [
        sh:path holon:inheritedRole ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:in ( "shape" "scene" "event" "fluent" "named-query" "reactor" "evidence" "ontology" "taxonomy" )
    ] ;
    sh:property [
        sh:path holon:referenceOrder ;
        sh:maxCount 1 ;
        sh:datatype xsd:integer ;
        sh:minInclusive 1
    ] .
```

The shipped shape also constrains graph order and status and the role on every
reference. Two rules are enforced at write time in `holon_catalog.py` rather than
in SHACL: slug uniqueness across the catalog (`slug_taken`), and no cycles
through `holon:references` (`reference_cycle`). A hand-edited catalog can
therefore still contain either; the loader tolerates both.

## 5. Phases

Sizes are relative (S, M, L), not time estimates.

### Phase 0 — Verify and decide (S, no code) — done 2026-12-02

1. **What the live default graph shows.** On the live Fuseki, a plain
   `SELECT (COUNT(*)) WHERE { ?s ?p ?o }` returns **0** on all seven datasets
   (`admin`, `chloe`, `dell`, `ds`, `hcg`, `storme`, `worldtest`), while
   `GRAPH ?g { ?s ?p ?o }` finds data in each of them (8 triples in `admin` up to
   860,118 in `dell`). So no live dataset
   has a union default graph, and a query that names no graph does **not** reach
   graph-level data today. The `default_union=True` in `tests/_rdfstore.py` is a
   property of the test store, not of the deployment.

   **That is not the end of it.** On the same live store,
   `SELECT (COUNT(*)) WHERE { GRAPH <urn:x-arq:UnionGraph> { ?s ?p ?o } }` returned
   every triple in the named graphs of a dataset whose default graph is empty
   (checked on `admin`, 8 triples). `urn:x-arq:UnionGraph` is Jena's built-in name
   for the union of all named graphs. In `acl.authorize_query` it is just another
   concrete IRI, `persona_of_graph` maps it to no persona, and it falls through as
   "org ground truth, always readable". Run against the real function, a non-admin
   caller is **allowed** to run `GRAPH <urn:x-arq:UnionGraph> { ... }`,
   `FROM <urn:x-arq:UnionGraph>` and `GRAPH <urn:x-arq:DefaultGraph> { ... }`, while
   the same query naming another person's private graph is refused. The live bridge
   was not attacked as a non-admin; the store behaviour was confirmed as an admin and
   the ACL behaviour on the real function with a stub.

   This is a gap in the existing graph-level ACL, not something the catalog
   introduced, but it would let any identified caller read every holon's graphs
   whatever the catalog says, so it had to be closed before holon-scoped read
   gating (Phase 5) means anything. **Fixed** (PR #117): any `urn:x-arq:` graph
   reference is now a dynamic reference, admin-only for reads and refused to
   everyone for updates, the way `GRAPH ?g` already was. It covers `GRAPH`, `FROM`,
   `FROM NAMED`, `WITH`, the update verbs, the RDF 1.2 fallback scan and `GET /graph`
   (which goes through the same check). `/graph-op` and the Fluree lane were **not**
   checked separately, and Fluree may have reserved graph names of its own.
2. **Baseline.** 2146 passed, 217 skipped, 0 failed before Phase 1.
3. **D1 to D8** are the decisions in section 3 of this document.

### Phase 1 — Catalog foundation (M, additive, no behaviour change)

- `conn.py`: split roles into dataset-level and holon-level; add `catalog`;
  add `Conn.holon_graph(holon_iri, role, ordinal)` as the only place these IRIs
  are minted (reuse `_IRI_UNSAFE`). `describe()` and `graph()` are unchanged.
- New `holon_catalog.py`:
  - `HolonGraphs` (role to ordered graph tuple, plus references);
  - `resolve(client, conn, holon)`, `owner_of(client, conn, graph)`,
    `list_holons`, `create_entry`, `add_graph`, `retire_graph`;
  - cached through `RegistryCache` (`kind="catalog"`), invalidated by every
    catalog write;
  - a compatibility resolver: for a dataset with no catalog, `resolve` returns
    the implicit root holon mapped onto today's `conn.graph(role)` graphs, with
    the `fluent` role resolving to the same events graph as `event` (D8);
  - `resolve` allows one graph under two roles for the same holon. Catalog
    ownership stays one holon per graph.
- `shapes/catalog.ttl` (section 4) added to `BUNDLED_SHAPES`.
- `acl.py` / `audit`-style guard: `is_catalog_graph(target, holons_graph)`,
  denying non-admin writes and replaces. The catalog graph IRI is derived from the
  holons graph IRI, mirroring `audit_graph()`.
- Tests: `tests/test_holon_catalog.py` on `RdfStore`; a compatibility test
  modelled on `test_bank_scoped_graphs.py` (no catalog means byte-identical
  behaviour); a lint-style test that nothing outside `conn.py` and
  `holon_catalog.py` builds a holon graph IRI from a string.

### Phase 2 — Create and write path (M) — implemented

Shipped:

- `routes/catalog.py` and `holonbridge_mcp/tools/catalog.py`: `POST /catalog/holon`
  (mint, write the entry and declare its graphs in one SPARQL Update under the write
  lock, so creation is atomic), `GET /catalog/holons`, `GET /catalog/holon/{id}` (IRI or
  slug, with the read scope per role), `POST /catalog/holon/{id}/graph`,
  `POST /catalog/graph/retire`, `POST` and `DELETE /catalog/holon/{id}/reference`.
  Reads are open to any identified caller (D7). Every change goes through
  `acl.check_write` on the catalog graph, which allows administrators only, and is
  audited as a mutation of that graph. The gate is one function,
  `_require_catalog_writer`, so letting ordinary callers create holons later is a
  one-place change.
- `POST /holon` (MCP `create_holon`) accepts `holon` and `role`. `role` alone picks the
  holon's first active graph for that role and beats the DataBook's own
  `graph.named_graph`; a named graph must be one the holon owns. A holon that is not
  catalogued is a 404, and a write that cannot be placed in the holon (no active graph
  for the role, retired graph, graph owned by someone else, role/graph mismatch) is
  refused. It is never redirected to a dataset-wide graph. Without `holon` nothing
  changes.
- `acl.py`: `check_write` and `check_replace` also accept a holon-level grant
  (`<holon> holon:grantsWrite|grantsReplace <person>`) when a catalogued holon owns the
  target. Ownership is read from the catalog graph on every call, never from the cached
  snapshot, because an authorisation decision must not be a minute stale. A holon-level
  grant covers graphs added later, `grantsWrite` still implies no replace, and the
  catalog graph itself stays administrator-only whatever grants exist. Delegations keep
  their graph-level behaviour.

Moved out of Phase 2, with reasons:

- **Default shapes graph resolved through the owner** moves to Phase 4. Validation takes
  one shapes-graph IRI, and a holon can have several own and referenced shape graphs.
  Resolving to one of them would silently drop the dataset's bundled shapes (identity,
  delegation, fluent) from every write into that holon. It needs a merged-shapes
  mechanism first, so until then writes into a catalogued holon validate against
  `conn.shapes_graph`, exactly as before.
- **Holon-scoped write lock** moves with it. Nothing takes it until ingest does, so
  adding an unused lock key now would be dead code. Catalog writes already take the
  dataset lock.

Not added: a route to manage holon-level grants. They are triples in the holons graph,
written by administrators the same way graph-level grants are.

### Phase 3 — Read path (M) — implemented

`GET /holon` (and MCP `get_holon`) reads a catalogued holon from its own and referenced
graphs. A holon with no catalog entry, and the implicit root, take the dataset-wide path
unchanged: `tests/test_legacy_read_queries_golden.py` compares every query that path emits
against strings captured before this change.

- `persona_scope.resolve_scope_graphs(..., holon=)` replaces only the ground-truth tier. The
  persona tiers are dataset-level and stay above it. A catalogued holon has no separate
  structural graph, so its `scene` graphs stand in the `holons` role. `ScopedGraph` gains a
  `source` (`own`, `referenced`, or `None` for every other graph).
- Ranks inside the holon tier: every own graph shares one rank, so content spread over several
  scene graphs reads as their union; each referenced graph then takes its own lower rank in
  reference order, so the holon overrides what it inherits (per predicate, as for personas).
- `holon.py`: `as_of_query`, `_list_mode_fluents` and `_boundary_shapes` take a `ReadGraphs`
  (built by `read_graphs` from the catalog entry) and emit `VALUES ?g { ... } GRAPH ?g { ... }`
  blocks through `rdfutil.in_graphs`, which refuses an IRI that could not sit in a SPARQL IRI
  reference. The graphs come from the catalog, never from a request, so this does not conflict
  with the fail-closed rule for raw SPARQL. Each triple pattern of a join is matched in any one
  of the graphs, so a fluent's type and the link that attaches it may sit in different scene
  graphs.
- Fluent history is read through the `fluent` role (D8): for a legacy holon that is the events
  graph, for a catalogued holon its own and referenced `fluent` graphs.
- Predicate discovery reads the ontology graphs the holon references, then the dataset ontology
  as the shared baseline. Boundary shapes come from the holon's own and referenced shape graphs,
  then the dataset shapes graph. The baseline stays visible so a holon that references nothing
  still sees the core vocabulary.
- The frontmatter of a catalogued projection has a `catalog` block (the entry, plus `readScope`
  per role marking each graph own or referenced), and its `graph` block lists the graphs.
  `graph.named_graph` and `scene_graph` are kept, both set to the holon's first active own scene
  graph, because `POST /holon` reads `graph.named_graph` to find a write target from a projection.
- `GET /graphs` marks each graph a holon owns with `holon`, `holonRole` and `graphStatus`, and
  marks the catalog graph `holonRole: catalog`. Unowned graphs are listed exactly as before.
- `GET /holon` resolves `iri` through the catalog, so a slug works too.

Limits to know about, none fixed here:

- **Inbound neighbours stay inside the holon's scope.** A child asserts `isPartOf` in its own
  graphs, so a catalogued parent finds a child only if the child's triple is in a graph the
  parent reads. Children that live in other holons' graphs are not listed. Reading across
  holons would widen what a caller can see beyond what the holon encapsulates; that is a
  decision for Phase 5's read gating, not an accident of this query.
- **References are not transitive.** A holon sees the graphs it references, not what those
  graphs' owners reference.
- **A predicate chain must sit in one ontology graph.** `rdfs:subPropertyOf*` runs inside one
  graph at a time, the same limit as Jena's SHACL flattening. A sub-property declared next to
  its root in one graph works; a chain that crosses graphs does not.
- **Lifecycle is not holon-aware.** `holon_exists`, `write_block`, `tombstoned_filter` and
  `set_holon_lifecycle` read and write the dataset-wide holons and scene graphs, so lifecycle
  changes cannot be applied to a catalogued holon, and it is effectively always Active. Phase 4
  did not change this (see the Phase 4 limits).
- As-of reads are still ground truth only, as before.
- Tested on rdflib with the default graph not a union; no live Jena run of the catalogued
  queries.

### Phase 4 — Fluent and validation (L) — implemented

What shipped:

- `fluent.FluentGraphs` names the graphs one fluent write touches: `ledger` (the holon's
  first active own `fluent` graph), `scene` (its first active own `scene` graph), `state`
  (the scene read scope), `history` (the fluent read scope), `ontology` and `shapes`. For a
  holon with no catalog entry it is the legacy graphs and every query is unchanged, pinned by
  a golden file (`tests/data/legacy_fluent_queries.json`). `for_holon` refuses a holon with
  no active `fluent` graph (409); a write never falls back to a dataset-wide graph.
- `update_fluent`, `update_fluents` and `prior_value` take `graphs`. The operation mode is
  read from the holon's scene graphs, its referenced ontology graphs and the dataset
  ontology. `POST /fluent/update`, `/fluent/transaction` and `GET /fluent/{id}/prior` take
  `holon` (IRI or slug), as do the MCP tools. The ACL check covers `[ledger, scene,
  sequences]`, so a holon-level grant works.
- A fluent's current value must live in the holon's write scene graph. `ensure_scene_home`
  refuses a write when the value is held in another scene graph the holon reads, instead of
  leaving two values.
- `shacl.load_shapes` merges several shape graphs (each parsed on its own, unioned), and
  fails closed on an unparseable one. `validate_full` and `validate_delta` accept one IRI or
  several. A write into a graph a catalogued holon owns is validated against its own and
  referenced shapes plus the dataset shapes graph (`ingest.default_shapes_for`), so the
  bundled identity, delegation and fluent shapes keep applying.
- `portal.governing_portals` reads the fluent's declaration from the holon's graphs. Without
  that a portal would not see a catalogued fluent and the check would pass it.
- Event-log writers keep the `event` role; fluent history is addressed through `fluent` (D8).

Limits, stated plainly:

- **Writes still take the dataset lock.** A holon-scoped write lock is deferred: narrowing it
  needs every writer of a shared graph audited first.
- **Lifecycle, portal traversal and trigger fluent actions stay dataset-wide.** Lifecycle
  changes cannot be applied to a catalogued holon.
- A fluent's current value lives in the first active own scene graph. A value in a retired
  graph is not detected by `ensure_scene_home`, and a holder-scope join needs both sides in
  one graph.
- Merged shapes union the constraints of a shape IRI described in more than one graph.
- Not done: `POST /catalog/holon/{id}/split-fluents` (optional above),
  `structural_freeze._protected_triples`, and holon-aware shape resolution in
  `scheduler/proposer.py` and `scheduler/runner.py`.
- Tested on rdflib and stubs (pyshacl for the gated cases), not a live Jena.

### Phase 5 — Holon-scoped queries, read gating, export (M to L) — implemented

What shipped:

- **Holon-scoped queries.** `POST /sparql/select` and `/sparql/construct` (and the MCP
  `sparql_select`, `sparql_construct`) take `holon`. The bridge resolves the holon's scope
  (`HolonGraphs.scope_graphs()`: its own active graphs in every role, then its references) and
  sends it as SPARQL Protocol parameters, not as rewritten query text: `default-graph-uri` for
  each scope graph, so a query naming no graph reads their merge, and `named-graph-uri` for each,
  so `GRAPH <g>` over any other graph matches nothing and the protocol dataset replaces
  `FROM` / `FROM NAMED` in the text. `fuseki.dataset_params` builds the query string.
  With `graph` as well, `graph` must be in scope and becomes the only default graph. An unknown
  holon is a 404. A store that cannot take dataset parameters (Fluree) is refused (400
  `holon_scope_unsupported`) rather than run dataset-wide. Fail-closed handling of variable graph
  positions is unchanged, and the text is still checked graph by graph.
- **Read gate (D7).** `POST /catalog/holon/{id}/read-access` (administrators; MCP
  `set_holon_read_access`, and `restricted` on create) marks a holon restricted. `acl.holon_read_gate`
  then refuses a read of any graph a restricted holon owns unless the caller is an administrator,
  is named by the holon's `holon:grantsRead` (written to the holons graph like `grantsWrite`;
  it covers graphs added later), or holds a read delegation naming that graph. It runs inside
  `authorize_query` for every graph the query names and for the scope graphs of a holon-scoped
  query, so `/sparql`, `GET /graph`, projections and portals are covered; `GET /holon` calls it
  on the holon's scope. A scoped query over a holon that references a restricted holon's graph
  is refused unless the caller may read that holon too: a reference gives sight to the holon, not
  to its readers. Ownership and the flag are read from the catalog graph on every call, not
  the cached snapshot. The default is open, so nothing readable before is gated.
- **Export.** `POST /admin/dataset/export` and `export_dataset` take `holon`: a zipped TriG of
  the graphs the holon owns (every role, retired included), with its slug, graphs, references and
  flag in the manifest; no default graph and no referenced graph. Still administrators only.
  Retention is counted per kind, so holon exports and whole-dataset exports never push each other
  out.

Limits, stated plainly:

- **Import is not implemented.** The export carries what an import would need, but minting a new
  holon from one, with a link back, needs a decision on rewriting graph IRIs and is left out.
- **Read named queries are definer's rights.** Registration checks the graphs an update body
  writes, not those a read body reads, and invocation is gated by Toolset. A registered named
  query can therefore read a restricted holon's graphs for its invokers. Gating read bodies at
  registration is a follow-up.
- **Restriction covers content, not existence.** `GET /catalog/...` still lists a restricted
  holon, its graph IRIs and references to any identified caller. Event and fluent graphs are
  restricted with the holon; there is no per-role setting.
- **Roles do not grant holon reads.** A Role's ReadGrant is scoped to a persona; only the holon's
  `grantsRead` and delegations apply.
- **Fuseki only**, and not yet run against a live Fuseki: `tests/test_holon_scope_live.py` checks
  the protocol behaviour (merged default graph, unlisted named graphs matching nothing, protocol
  dataset replacing `FROM`) and is skipped unless `HOLONBRIDGE_TEST_FUSEKI_URL` is set. The unit
  tests use an emulation of that behaviour.

### Phase 6 — Per-holon registries (L, optional, last) — 6a, 6b, 6c and 6d implemented

Named queries, rules, triggers, portals, pipelines. The catalog already allows
declaring a `hasNamedQueryGraph`. Lookup becomes holon first, then dataset. Split into
four PRs: **6a** named queries (done), **6b** rules (done), **6c** triggers and trigger
sweeps (done; sweeps iterate catalog entries with a reactor graph), **6d** portals (done; pipelines
deferred, see below).

**Roles.** There is no separate rule role: a holon's rules and triggers both live in its
`reactor` graphs, told apart by type as the loaders already do. The dataset keeps them in
two graphs, so `registry_view` takes the dataset graph to fall back to (`named-rules` for
rules, `named-triggers` for triggers).

**The shape every registry follows (`holon_registry.py`).** A holon's registry for a role is
the union of graphs, highest precedence first: its own active graphs for the role (declared
order), the graphs it references as that role, then the dataset graph. An id found in more
than one keeps the first, and each shadowed definition is reported as a warning, as the
loaders already do for a duplicate inside one graph. A request naming no holon never comes
through it. Cache entries for a holon are keyed by holon and a digest of its sources, and
invalidating a registry kind drops that family too, since a write to one graph can change
several holons' views.

**6a: named queries.** Every named-query route and MCP tool takes an optional `holon`.

- *Read:* list, get and schema resolve in the merged registry (entries say which graph they
  came from). The read gate runs over every source graph on each request.
- *Run:* a read runs against the holon's scope graphs through the Phase 5 dataset
  parameters; `graph` must be inside the scope, a `targetGraph` outside it falls back to the
  whole scope. An update names its graphs itself (checked at registration), so `holon` only
  chooses where it is found.
- *Register:* into the holon's first own `named-query` graph under `{holon}:query:{id}`; an
  id it already registers is overwritten in the graph where it lives (the old node removed,
  including a hand-authored IRI). A holon with no such graph is refused (409
  `no_registry_graph`): graph creation stays an administrator's catalog act.
- *Delete:* only from a graph the holon owns (409 `not_own_registry` otherwise), so a holon
  cannot remove an inherited or dataset definition from under its owner. Deleting a
  shadowing definition uncovers the inherited one.

**6b: rules.** The rule routes (`list`, `get`, `run`, `run-all`, `reload`) and MCP tools take
`holon`; rules have no register or delete route, so there is no write side. A holon run:

- finds the rule in the merged registry (own `reactor` graphs, referenced, then the dataset's
  `named-rules`; first definition wins, shadowed ones reported; declared `order` kept);
- reads through the holon's scope: `execute_named_rule` takes a `scope` (the dataset
  parameters) that the CONSTRUCT runs against, so a rule cannot derive from graphs outside
  the holon;
- **writes only into an active graph the holon owns** (400 `target_outside_holon`, checked
  for a dry run too and for a `target_graph` override). A rule found through a holon is that
  holon's to run; one aimed at the dataset's graphs or another holon's is refused, which
  also means a dataset rule seen through a holon cannot be run from it. In `run-all` such a
  rule is reported in `errors` and the rest run.

The shared checks (resolve the holon and gate the read; build the scoped dataset) are in
`routes/holon_scope.py`, used by 6a, 6b and 6c.

**6c: triggers and sweeps.** The trigger routes (`list`, `get`, `evaluate`, `register`,
`status`, `delete`, `reload`) and MCP tools take `holon`. A holon's triggers live in the same
`reactor` graphs as its rules. The design decision is *who fires*:

- **A holon's triggers fire only from graphs it owns.** An inherited trigger is listed, marked
  `firesHere: false`, and fires for its owner. The firing ledger is keyed by (trigger node,
  focus), so a trigger shared by two holons through a reference would otherwise be one ledger
  entry fired for whichever holon evaluated first. Owner-only keeps it unambiguous.
- **Resolution and scope.** The condition resolves through the holon's merged named-query
  registry and the rule through its merged rule registry (own, referenced, dataset). The
  condition, and a reviewed trigger's CONSTRUCT, run against the holon's scope; an
  auto-executing trigger runs `execute_named_rule(scope=...)`. The candidate queue and the
  ledger stay dataset-level.
- **Writes stay inside.** A rule's target must be an active graph the holon owns: refused at
  registration, status re-activation and manual evaluation (400 `target_outside_holon`), and at
  firing it is a `failed` firing that runs nothing, not even the condition. Rule actions only:
  agent and fluent actions are refused in a holon for now (400 `holon_action_unsupported`; a
  hand-authored one is a `failed` firing).
- **Definer's rights still apply.** `armedBy` is re-checked at firing as before, and for a
  holon trigger the definer must also be able to read every graph in the holon's scope (a holon
  made restricted after the trigger was armed stops it; no cached verdict outlives a change in
  the scope graphs).
- **Register** writes into the holon's first own reactor graph under `{holon}:trigger:{id}`
  (409 `no_registry_graph` when it owns none); an id the holon already has is replaced where it
  lives, including one hand-authored under another IRI. **Status** and **delete** act only on a
  trigger in an own graph (409 `not_own_registry`).
- **Sweeps and hooks.** `triggers.evaluate_all` runs the dataset's triggers as before and then
  each catalogued holon that owns a reactor graph. The post-write hook narrows holons to those
  whose read scope reaches a graph written (unknown graphs mean all of them); the fluent hook
  and the scheduler's temporal sweep visit every holon with triggers. A holon's failure is
  logged and does not stop the others, and a dataset with no catalog is evaluated exactly as
  before. What a write touched is worked out once, not once per holon.

Not changed: a holon's triggers still run as the bridge in a firing's own writes without
re-entering the evaluator (`_evaluating`), so a chain advances one evaluation at a time as it
does at dataset level.

Not changed: an unscoped `run` is still definer's rights and not read-gated; read-query
bodies are not gated at registration. Toolset reachability still keys on the query IRI, so a
holon query reaches a persona only through a toolset that names `{holon}:query:{id}`.

**6d: portals.** The portal routes (`list`, `get`, `register`, `status`, `delete`, `traverse`) and
MCP tools take `holon`. Portals live in the holon's `reactor` graphs beside its rules and triggers
(told apart by type; no new catalog role); the dataset keeps them in `portals`, which comes last in
the merged view. The decisions:

- **Governance follows the write.** A portal makes its position property portal-governed, so a
  fluent written through a holon (`POST /fluent/update`, `/fluent/updates` with `holon`) must be
  checked against that holon's portals as well as the dataset's. `governing_portals` therefore
  reads portals from the holon's registry graphs (own, referenced, dataset) and its fluent
  declaration from the holon's scene graphs. Reading only the dataset graph would let a holon
  portal fail open. A dataset-wide write of the same fluent IRI is a separate, legacy state and is
  not governed by a holon's portal.
- **Crossing through a holon.** The portal is found in the merged registry, so an inherited portal
  can be crossed through the inheritor. The traveller's position fluent is read from the holon's
  scene graphs, its current value and the transaction use the holon's fluent graphs
  (`FluentGraphs.for_holon`, 409 `no_graph_for_role` if it has no fluent graph), and the lock and
  effect named queries come from the holon's merged named-query registry and run over its scope
  (Fuseki only, 400 `holon_scope_unsupported` otherwise). The caller needs the write grants
  `POST /fluent/update` needs with `holon`, and read access across the scope.
- **Register** writes into the holon's first own reactor graph under `{holon}:portal:{id}` (409
  `no_registry_graph` when it owns none); an id the holon already has is replaced where it lives,
  including one hand-authored under another IRI; an inherited or dataset portal of the same id is
  shadowed, not touched. The lock and effect are resolved through the holon's registry, and
  `boundary_shapes` must be a graph in the holon's scope (400 `graph_outside_holon`). **Status**
  and **delete** act only on a portal in an own graph (409 `not_own_registry`).

Not changed: lifecycle `write_block` and `resolve_successor` stay dataset-wide, as before; trigger
fluent actions (`fluent_trigger_action`) still check the dataset's portals, since agent and fluent
actions are not supported in a holon.

Known limits: **pipelines are deferred** (they stay dataset-wide; the decision was to land portals
first and see how holons use the registries); the 409 `portal_governed` message can name the id of
a portal in a referenced graph the caller may not read.

### Phase 7 — Adoption and compatibility (S) — implemented

`POST /catalog/adopt` (administrators; MCP `adopt_catalog_holon`) writes one catalog entry
over graphs a dataset already has, in one atomic write, so no data moves
(`hc.adopt_entry`; `entry_insert` takes explicit graph IRIs for it). With no body beyond a
slug the holon owns the dataset's scene, events (for both `event` and `fluent`, the legacy
shape), shape, named-query and trigger graphs: the implicit root made explicit, with a
minted `urn:holon:{slug}-{uuid}`. `roles` limits which of those are adopted (`scene` is
required); `graphs` (role to IRIs) replaces the default for a role or adds one;
`restricted` adopts read-gated.

What adoption gives a dataset: a name and identity for its content, so queries can be
scoped to it, its graphs read-restricted, exported, and subordinate holons extracted from it
(adopt, then `extract`, is the migration path off a dataset-wide layout, one subject set at a
time). A dataset that never adopts anything behaves as before.

Refused: a graph another holon owns (409 `graph_owned`, naming the owner), a bridge system
graph (400 `system_graph`: the registries, holons, catalog, ontology, taxonomy and audit
graphs; reference the ontology and taxonomy instead), an unusable IRI, more than 50 graphs,
a taken slug.

Known limits:

- **Fluents declared in the holons graph.** A legacy fluent's declaration is read from the
  dataset holons graph, which no holon may own, so writing that fluent through the adopted
  holon fails ("no holon:fluentOperationMode declared") until the declaration is copied into
  an adopted scene graph. Legacy writes (no `holon`) are unaffected. This is pinned by a
  test, not fixed.
- Existing subjects are not rewritten and are not made parts of the adopted holon, so
  `get_holon` on the adopted holon shows only what is asserted about its own IRI.
- There is no un-adopt; a holon cannot yet be removed from the catalog.
- `restricted` on a whole dataset gates everything it owns for all but administrators and
  named readers, which is rarely what a first adoption wants.
- The architecture DataBook is the Phase 0 document; each merged PR has its `whats-new` entry.

### Phase 8 — Extract a subordinate holon (M) — implemented

`POST /catalog/holon/{id}/extract` (administrators; MCP `extract_catalog_holon`) moves a
set of subjects out of a catalogued holon into a new one. `holon_extract.extract` builds
**one SPARQL Update** under the write lock, so the new catalog entry, the move and the
containment links succeed or fail together: `hc.entry_insert` (the pure half of
`create_entry`) writes the entry; a `DELETE`/`INSERT` moves every triple whose subject is in
the set from the parent's own scene graphs to the new holon's first scene graph; ledger
entries (`?a hevt:forFluent ?f`, `?f` in the set) move from the parent's own fluent graphs
to the new holon's first fluent graph; and `INSERT DATA` adds `C isPartOf P` to a scene
graph of each holon and `s isPartOf C` for each moved subject, so the parent lists the child
and the child lists its parts.

- Subjects keep their IRIs. The new holon inherits the parent's read restriction (always)
  and a copy of its references (unless `inherit_references` is false).
- Refused before anything is written: unknown parent (404), taken slug (409), no subjects,
  too many (500), an unsafe IRI, a subject that is itself a catalogued holon (400), a
  subject the parent's own scene graphs do not describe (404, named in the message), a
  blank-node object in a moved triple (409 `blank_node_objects`), and ledger entries to
  move when the new holon declares no `fluent` role (409 `no_graph_for_role`).
- Moved subjects are reached through the new holon: `get_holon` on it lists them as parts
  (tested), and a query scoped to it reads their triples. `get_holon` on a moved subject's
  own IRI reads the dataset root and no longer finds it.
- Not done, by design: renaming subjects; moving event, shape, named-query or reactor graphs
  or `hevt:Transaction` records (they stay with the parent); firing fluent triggers; consulting
  lifecycle; leaving a portal behind (a follow-up if wanted); moving triples only reachable
  through a blank node.
- Not verified: that Jena applies a multi-operation update as one transaction. Tests run on
  rdflib, which does, and count one update request per extract. `succession.py` remains
  the precedent for a multi-step change with an undo; extract has no undo.

## 6. PR sequence

1. Phase 0 DataBook, then Phase 1.
2. Phase 2.
3. Phase 3 (done).
4. Phase 4 (done).
5. Phase 5 (done).
6. Phase 8 (done).
7. Phase 7 (done).
8. Phase 6 last, if the first five phases see real use. 6a (named queries), 6b (rules), 6c (triggers) and 6d (portals) are done; pipelines per holon are deferred.

Each PR carries its own tests and its `whats-new` entry, and leaves a
catalog-less dataset unchanged.

## 7. Test strategy

- Add a `default_union` switch to `RdfStore` so encapsulation tests can run with
  and without a union default graph.
- Contract test: no catalog means byte-identical behaviour across `graph()`,
  `describe()`, `get_holon` and the write path.
- Jena and Fluree lanes: multi-graph atomic update, and Fluree's requirement that
  graph store calls always name a target graph.

## 8. Risks and things I did not verify

- **Default graph.** Checked live (Phase 0): not a union on any of the seven datasets. The union was reachable by name through `urn:x-arq:UnionGraph`, which the ACL cleared; fixed in PR #117. See Phase 0.
- **Locking.** The write lock is in-process only; several bridge processes on one
  dataset are still uncovered, as today.
- **Fluree.** Named-graph handling and the per-ledger endpoints need their own
  test lane before relying on the multi-graph update.
- **Web apps.** Navigator assumes one ontology graph per dataset in several tabs
  and write paths; ontology and taxonomy stay dataset-level, but the screens will
  need the catalog to show holon-level graphs.
- **Not read:** `fluent.py`, `triggers.py`, `portal.py`, `pipeline.py` in full;
  call sites were found by search. The `RegistryCache` and shape-installation
  mechanisms were read directly.
