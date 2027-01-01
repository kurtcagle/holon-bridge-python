---
id: https://w3id.org/databook/holon-bridge-python-whats-new
title: "What's New — holon-bridge-python"
type: databook
version: 1.0.70
created: 2026-09-27
updated: 2026-12-31
author:
  - name: Kurt Cagle
    iri: https://holongraph.com/people/kurt-cagle
    role: orchestrator
  - name: Claude Sonnet 5
    role: transformer
description: >
  Running log of substantive changes to holon-bridge-python, newest entry
  first. "Substantive" means a merged PR, a fixed bug, or a shipped
  feature someone would want to know about without reading the full commit
  history -- not every commit. Update both the prose entry below and the
  hb:ReleaseNote data block whenever something substantive ships; bump
  `version` and `updated` on every edit, `created` never changes.
process:
  transformer: "Claude Sonnet 5"
  transformer_type: llm
  transformer_iri: https://api.anthropic.com/v1/models/claude-sonnet-5
  timestamp: 2026-09-27T23:55:00Z
  agent:
    name: Claude Sonnet 5
    role: orchestrator
---

## How to update this file

1. Add a new dated section at the top of **Log**, below this section --
   newest first, same shape as the existing entries: a short heading, a
   bullet per substantive change, a link to the PR or commit for each.
2. Add a matching `hb:ReleaseNote` resource to the data block at the
   bottom for each bullet -- same date, same one-line label, a
   `dcterms:description` a sentence or two longer than the bullet, and
   `rdfs:seeAlso` pointing at the same PR/commit link.
3. Bump `version` (patch bump for a normal update) and `updated` in the
   frontmatter. `created` stays 2026-09-27 forever.
4. If this file gets long enough that scrolling past old entries is
   annoying, move everything older than a few months into
   `whats-new-archive.databook.md` and leave a one-line pointer here --
   not needed yet.

## Log

### 2026-12-31 (a header with a context keeps its standard fields too)

- **The header graph of a packet now has the standard fields as well**, such as the title and the process stamp, with the
  predicates that `databook push` gives them. Until now it had only what the header's own `@context` names. Nothing that
  was in it is changed or left out. A header without a `@context` still gets no graph. [PR 147](https://github.com/kurtcagle/holon-bridge-python/pull/147).
- **Fields that a profile or the DataBook's own shapes name are in it too.** A profile is never fetched: it has to be one
  that comes with DataBook, or the DataBook has to hold a copy.
- **DataBook library 2.1.0**, which has the header fields. `pyproject.toml` now asks for 2.1 or later.

### 2026-12-31 (the answer of `/ingest` says what landed)

- **Fixed: the ingest stage always said 0 triples.** `triplesWritten` is now the number of triples in the payload, RDF 1.2
  included. It doesn't say how much the graph grew: merging the same payload again gives the same number.
  [PR 146](https://github.com/kurtcagle/holon-bridge-python/pull/146).
- **The answer has the result of the shapes check**, in `validated` and `validation`, as `/graph/push` has. So the sender
  sees warnings too, which don't stop a payload and were not mentioned.
- **RDF blocks that were not landed are named in `warnings`.** `/ingest` takes the first `turtle`, `turtle12` or `json-ld`
  block of a DataBook and no other, which hasn't changed.

### 2026-12-31 (running a stored query needs the access to do what it does)

- **Running a stored query now checks what the caller may read**, as sending the same text to `/sparql/select` does.
  The caller needs read access to every graph the query reads, its `targetGraph` and a graph supplied by a parameter
  included. A query over graphs it does not name (`GRAPH ?g`) is for administrators. Named projections and projection
  hooks ask the same. Administrators are unaffected. [PR 145](https://github.com/kurtcagle/holon-bridge-python/pull/145).
- **A stored update can still be given to people without giving them its graph**, where its definition names the graph.
  Where a parameter picks the graph, the caller needs write access to it.
- **Fixed: a value with an apostrophe failed where a stored query writes its placeholder inside quotes.** Placeholders
  belong outside quotes.

### 2026-12-31 (running a named rule needs the access to do what it does)

- **Running a rule now checks the caller's access to the graphs involved.** The caller needs write access to the graph
  the run writes, replace access too for `Replace`, `Sync` and `Supersede`, and read access to what the rule reads.
  Administrators are unaffected. [PR 144](https://github.com/kurtcagle/holon-bridge-python/pull/144).
- **Pipelines ask the same of whoever starts them**, for every rule stage, before the first one runs. That goes for
  `/ingest` with a `pipeline` too, which now also treats a pipeline the caller cannot reach as unknown.
- Triggers and scheduled tasks don't change. A trigger's definer was held to this already, and only an administrator can
  set up a task.

### 2026-12-31 (named rules can be checked before they write)

- **A named rule can name the shapes its result must meet**, with the new optional property `hb:validateWith`. The
  bridge checks the result first. On a violation nothing is written, and the run answers 422 with what broke. A
  misspelt or empty shapes graph refuses the run too. A rule without the property behaves as before. This closes
  [issue 89](https://github.com/kurtcagle/holon-bridge-python/issues/89). [PR 143](https://github.com/kurtcagle/holon-bridge-python/pull/143).
- **What is checked follows the write mode**: the rule's output alone for `Replace` and `Sync`, and the output together
  with the target for `Append` and `Supersede`, where only new violations count. It holds for single runs, run-all,
  pipelines, scheduled tasks and triggers. Approving a rule's proposal checks it with the same shapes.
- **Fixed: `Supersede` rules failed on every run.** Two of the queries behind it used the `hb:` prefix without declaring
  it, which Jena refuses.

### 2026-12-31 (DataBook library 2.0.1)

- **The server now gets version 2.0.1 of the `databook` library.** The bridge reads and writes DataBooks exactly as it
  did with 2.0.0. What changed in 2.0.1 is in the command-line tools and the `view` page, which the bridge does not
  use. `/databook/to-rdf` keeps its graph names. No data needs changing.
  [PR 142](https://github.com/kurtcagle/holon-bridge-python/pull/142).

### 2026-12-30 (the DataBook reader comes from PyPI)

- **The `databook` library is now installed from PyPI**, where version 2.0.0 is out, and no longer from a commit on
  GitHub. It reads DataBooks exactly as that commit did. `pyproject.toml` takes any version 2, and `constraints.txt`
  says which one the server gets. An update that uses `constraints.txt` needs nothing else.
  [PR 141](https://github.com/kurtcagle/holon-bridge-python/pull/141).

### 2026-12-29 (one DataBook reader, shared with the DataBook CLIs)

- **DataBooks are now read and written by the `databook` library**, the one behind the version 2 CLIs
  (`python/` in [kurtcagle/databook](https://github.com/kurtcagle/databook)). It replaces two readers here, so
  `create_holon`, `create_message`, `/ingest`, `get_holon` and `/databook/*` agree with each other and with the CLIs.
  [PR 140](https://github.com/kurtcagle/holon-bridge-python/pull/140).
- **Changed: a block marked `mode=printed`, `hidden` or `reference` never lands.** It is there to be read. Until now
  `create_holon`, `create_message` and `/ingest` wrote one when it was the first RDF block, and a request can no longer
  name one with `block_id` either. Where every RDF block is marked, the request is a 400 that says so. To land the
  block, take the marking off. `/databook/to-rdf` with `parse_payloads` leaves such a block as text.
- **Older documents are read in full.** Ids inside the fence and a header in a `<script>` element were lost before, so
  `block_id` did not find a block and `graph.named_graph` did not count. The answer now has `warnings` that name the
  older form. A document already stored without its ids needs storing again to get them.
- **Documents with a fault still load, with a warning.** A fence that is never closed holds no data, and the blocks
  before it do. When two blocks have one id, the first wins. `/databook/*` refuses both, as it did.
- `/databook/to-rdf` with `parse_payloads` reads RDF 1.2, and `/databook/from-rdf` reads the result back.
- A receipt for a document in an older form, or with Windows line endings, has a new payload hash, because the payload
  no longer holds the annotations or the carriage returns. Sent again, it counts once as new and not as a duplicate.

### 2026-12-29 (graph permissions, read the way Jena reads a query)

- **`/sparql/*`: the graphs a query names are now found the way Jena finds them.** The check used rdflib alone, and the
  two do not read every text alike. A second reader (`holonbridge.sparql_text`) splits a text into tokens by Jena's own
  rules, for RDF 1.2 too, and what either reader finds counts. The `graph` field is checked like a graph in the query.
- **New refusals to know about.** For everyone: a comment that ends in a carriage return with no line feed, keywords
  with no space between them, and a graph whose IRI is relative or holds `..`, unless a plain `BASE` settles it. For
  everyone but administrators: `SERVICE`, and a `DESCRIBE` that does not say `FROM` which graphs. The message says what
  to change. RDF 1.2 queries and updates with prefixed graph names, refused until now, are accepted.
- **Other requests that name a graph are checked too.** `/validate` needs an identity, and read or write access to the
  graphs it names. `/graph-op` copy and add, and `/ingest` with `source_graph`, need read access to the source. So does
  `graph` when running a stored query or projection. A graph, sequence name or id that is not usable as an IRI is a 400.
- A stored query whose first keyword follows a parameter is now checked as an update when it is one. A shape may not
  use `SERVICE`. A trigger's rule or condition may not take a graph's name from its focus, unless an administrator
  defines it. A holon frozen by its lifecycle also refuses a SPARQL update that cannot be read as RDF 1.1.

### 2026-12-29 (two checks that could be passed by)

- **Working stores: `SERVICE` and `LOAD` are now refused however they are written.** Some spellings were missed, so an
  administrator's query could make the bridge fetch an address. New refusals to know about: a prefix whose name
  contains `service` (or `load`, in an update), and either word anywhere in a query where a less-than sign cannot be
  told from the start of an IRI. The message says what to change.
- **Approving evidence: RDF 1.2 candidates are now checked for fluent state.** They were read with rdflib, which knows
  only RDF 1.1, and a candidate it could not read was not checked. One that cannot be read is now refused (422
  `evidence_unreadable`) and stays Pending. A fluent value that is only quoted in a triple term is still let through.
- pyoxigraph is now a dependency and no longer an extra. The `working` extra still installs.

### 2026-12-29 (faster writes in the working store, and timings)

- **Adding a triple to a large working store no longer scans it.** Each update counted the whole store twice, about
  290 ms at 990,000 triples. The size is now kept up to date and stays exact: `INSERT DATA` and `DELETE DATA` cost a
  lookup for each triple (0.07 ms for one, at any size), and any other update one scan instead of two. `triples` in
  the answer means what it did.
- **Each working-store call logs a line** with the operation, its result, time waiting for a worker, time waiting for
  an earlier call, time working, and the size of the store or number of rows. Never SPARQL, graph names or owners.
- Unchanged: `WORKING_STORE_MAX_TOTAL` is checked before an update runs, so one update can go past it.

### 2026-12-29 (evidence graphs for holons)

- **A catalogued holon can own evidence graphs, for what has arrived and not been vetted.** New graph role `evidence`
  (`holon:hasEvidenceGraph`, minted as `{holon}:g:evidence:{n}`). It is opt-in: ask for it in `roles`, or use
  `add_holon_graph`. There is no dataset-wide evidence graph.
- **A holon query reads evidence only when it names the graph.** Evidence is in the holon's scope, so
  `GRAPH <...>`, the `graph` argument, the read gate and trigger wake-up all cover it, but a scoped query, named
  query or trigger condition that names no graph doesn't see it. Holons with no evidence graph behave as before.
- [PR #138](https://github.com/kurtcagle/holon-bridge-python/pull/138)

### 2026-12-28 (a persistent working store beside Fuseki)

- **An administrator can copy graphs into a private store, change them, and push back only what changed.** New
  `holonbridge.working_store` (pyoxigraph, optional extra `working`), routes under `/working` and MCP tools
  `get_working_store`, `check_out_graph`, `query_working_store`, `update_working_store`, `compare_working_graph`,
  `push_working_graph`, `discard_working_graph`. Off unless `WORKING_STORE_DIR` is set. One store per login and MCP
  instance (`HOLONBRIDGE_INSTANCE`), kept across restarts, holding graphs from any dataset the caller administers.
- **A push is all or nothing.** Refused if the original has moved, if the result breaks the dataset's shapes, if it
  touches a blank node that already exists, or if it is fluent state. A push whose answer was lost is recognised on
  the next try.
- **Literals keep their written form.** Oxigraph turns `1.50` into `1.5`; the copy's base keeps the original, so that
  is neither reported as a change nor sent.
- `GET /graph`'s read check moved into `routes.graphs.authorize_graph_read` so a check-out uses the same one. No
  change in behaviour.
- Tested on Jena Fuseki 6.1.0 and 5.5.0 (in-memory and TDB2 datasets). Not yet used with real data. An in-memory
  scratch store was left out on purpose; the store's usage counts are there to show whether one is needed.

### 2026-12-07 (DataBooks as RDF, prose and blocks in order)

- **A whole DataBook can be described as RDF and rendered back.** New `holonbridge.databook_rdf`, with
  `POST /databook/to-rdf`, `POST /databook/from-rdf`, `POST /databook/store`, `GET /databook/render`,
  `GET /databook/sequence` and MCP tools `databook_to_rdf`, `rdf_to_databook`, `store_databook`,
  `render_stored_databook`, `get_databook_sequence`. `create_holon` still lifts
  out one RDF block and drops the rest; this keeps the document. Frontmatter is a YAML literal on a `dbk:DataBook`
  node; the body is one `rdf:List` (`dbk:sequence`) of segments, each a `dbk:Prose` (Markdown literal) or a `dbk:Block`
  (any fence language: Turtle, SPARQL, Python, JSON...) with its `databook:id`, other header comments and
  `mode=...` directives. Source text is a literal typed by fence language (`lang:sparql`, `lang:python`).
- **Order is the list, nothing else.** No stored position (it would have to be renumbered on every insert); the index
  comes from a property path at query time. Blocks with a `databook:id` are named `<doc>#<id>`, other segments by
  content hash, so inserting a paragraph renames nothing around it.
- **The round trip is canonical, not byte-exact.** LF line endings, one blank line between segments, header comments
  in a fixed order, backtick fences. Every block's source and every prose passage come back unchanged, the form is a
  fixed point, and a DataBook already in it (the 1,311-line wizard DataBook is) comes back byte for byte.
  `parse_payloads` also yields each Turtle block as a derived named graph (TriG), ignored on the way back.
- **Storing is replace, into a graph dedicated to the document.** The sequence is blank-node list cells, so merging a
  document into a graph that holds it would make a second sequence (`from_rdf` refuses that, 422 on
  `/databook/render`). `POST /databook/store` reads the graph first and writes only if it is empty or holds nothing but
  this document; otherwise 409 `graph_not_dedicated` naming the foreign subjects, and nothing is written. It needs the
  read grant (to look) and the replace grant (to write). The check and the write are not one transaction. Not done: a
  holon graph role for DataBooks, so a document is stored by naming its graph, outside the holon catalog. The `dbk:`
  and `lang:` namespaces are provisional constants in one place.

### 2026-12-07 (validation reports can be kept, in a graph of their own)

- **A holon has a `report` graph role.** A catalogued holon now declares a report graph beside its scene, fluent and
  event graphs (`holon:hasReportGraph`), so there is a defined place for the SHACL reports of its data. A new holon
  gets one by default; a holon created earlier can add one with `add_holon_graph(holon, role="report")`. A dataset
  with no catalogued holons uses a new dataset-wide graph, `urn:{dataset}:validation-reports` (graph role
  `validation-reports`), which is also what the implicit root and `adopt` resolve to. Because a holon's read scope
  covers its own graphs in every role, a query run against the holon sees its reports with no extra plumbing.
- **`POST /validation-report` (`record_validation_report`) validates graphs as they stand and keeps the report.** It
  takes `target_graphs` (several are merged into a scratch copy first, so data, a draft graph and a decision log are
  checked as one body of data), an optional `holon`, `shapes_graph` (default: the holon's shape graphs, or
  `urn:{dataset}:shacl`), `context_graphs` and `merge_context`. The report is appended to the holon's report graph as
  a `sh:ValidationReport` typed `holon:StoredValidationReport`, with every node given an IRI (blank nodes stay only
  for SHACL path expressions) and `dcterms:created`, `holon:validatedGraph`, `holon:shapesGraph`,
  `holon:validatedHolon`, `holon:validatedBy` and violation and warning counts. Reports are append-only; "the current
  one" is a query (`validation_report.LATEST_REPORT_QUERY`), never a flag. Needs write access to the report graph
  (checked before validation starts) and read access to every graph named; with a holon, every graph named must lie
  in its scope (400 `graph_outside_holon`).
- **`GET /validation-report/location` (`get_report_graph`) says where a holon's reports go**, and whether it has
  declared a report graph, without validating anything. A catalogued holon with no report graph is refused (409
  `no_report_graph`) with the call that adds one, never silently redirected to the dataset-wide graph.
- **Not done:** `POST /validate` and the write gate still return their report without keeping it; reports are not
  pruned; the dataset's context shapes pack is not run for a stored report unless its shapes are named; Fluree
  stores are refused (400). Verified against Fuseki 6.3.0 for the validate, merge and write path; the route itself is
  tested against rdflib and pyshacl.

### 2026-12-03 (fluent state in evidence is refused, not diverted)

- **`approve_candidate` refuses a candidate that carries fluent state**, replacing the divert behaviour of the
  previous entry (Kurt's decision: refuse whole). Fluent state is as defined there. The refusal is `422
  fluent_state_in_evidence` with the total and the first 20 offending triples; nothing is merged or written and the
  candidate stays Pending, so it can be rejected or proposed again without the fluent state. A candidate with no
  fluent state, and an already-decided candidate (409, as before), behave as before. `hev:DivertedClaim`,
  `hev:divertedFluentTriples` and the `diverted` response field are gone.
- **Settled:** the trigger exception is a trigger whose condition matches accepted evidence and carries a fluent
  action; a mixed evidence-and-command packet is refused, not split. Open: whether to refuse at staging as well as at
  approval. Pending candidates already carrying fluent state would now be refused on approval; nothing scans for them.

### 2026-12-03 (approving evidence never writes fluent state)

- **`approve_candidate` diverts fluent state instead of merging it.** A candidate's Turtle is partitioned
  (`holonbridge/evidence.py`): a `holon:currentValue` or `holon:currentAssertion` triple, a `hevt:forFluent`,
  `hevt:supersedes` or `hevt:invalidatedAt` triple, and every triple of a `hevt:StateAssertion` (or of any subject
  carrying `hevt:forFluent`) is held back; the rest merges exactly as before through the same ACL- and SHACL-gated
  write. The held-back triples are kept on the candidate's own record as `hev:DivertedClaim` nodes, written in the
  same update as the decision, and the response gains `divertedFluentTriples` and a capped `diverted` list. A
  candidate that is all fluent state makes no write and is still decided. Declaring a fluent (`holon:fluentProperty`
  and so on) is not diverted. Claims are capped at 200 per candidate; the total is always recorded.
- **Settled design:** evidence is staged and, once approved, becomes working knowledge; commands are a separate
  pathway and may update fluents; a trigger acting on accepted evidence is the one exception.
  `docs/architecture/evidence-routing.databook.md` records it, a gap analysis and the remaining work.
- **Not done, and so not a security boundary yet:** `/ingest`, `push_turtle` and the graph routes still write any
  triple the caller holds a graph grant for; no envelope header declares evidence versus command; no general
  evidence-submission route (candidates are staged by pipelines, triggers and agents only); trigger fluent actions
  are dataset-wide only. Tested against the in-memory store, not a live Fuseki.

### 2026-12-03 (per-fluent write grants, scoped to a holon)

- **A `holon:FluentGrant` lets a person write named fluents without the three graph grants** (PR #110, brought up
  to date with the holon catalog). `POST /fluent/update` and `/fluent/update-many` accept the caller's graph grants
  as before, or a live grant that covers every fluent in the request. A grant gives no graph write, is revocable
  (the record is kept with `holon:revokedAt`), and may carry a `holon:validUntil`. `POST /fluent-grant`,
  `POST /fluent-grant/revoke` and `GET /fluent-grant` are admin only, checked against the real caller so `act_as`
  cannot mint one.
- **A grant is dataset-wide or for one holon, and never crosses.** `POST /fluent-grant` takes an optional `holon`
  (slug or IRI, 404 `unknown_holon` otherwise) stored as `holon:inHolon` under the catalog IRI. A write through a
  holon (`holon` on the fluent routes, which writes that holon's own graphs) is covered only by a grant for that
  holon; a dataset-wide write only by a dataset-wide grant; one holon's grant never covers another's. A record that
  names more than one holon covers nothing.
- **Audit:** `authorised_by` names the grant (the first, for a batch covered by several) and `authorised_reason`
  lists them all. The PR as first written joined several IRIs into one value, which is not an IRI.
- **Not done:** an MCP tool for grants; token expiry and "acting for" delegation (separate changes).

### 2026-12-03 (portals belong to a holon)

- **The portal routes and MCP tools take an optional `holon`** (`list_portals`, `register_portal`,
  `set_portal_status`, `delete_portal`, `traverse_portal`; `GET /portal/{id}` too). Without it nothing changes.
  With it the registry is the holon's merged view of its own `reactor` graphs, those it references and the
  dataset's `portals`; each entry says which graph it came from (`registry`) and whether the holon owns it
  (`owned`).
- **A holon's portal governs its position property for fluents written through that holon.** `update_fluent` and
  `update_fluents` with `holon` now check the holon's portals as well as the dataset's, so a portal registered in
  a holon cannot be bypassed by a direct write. A dataset-wide write of the same fluent IRI is unchanged.
- **Crossing through a holon** finds the portal in the merged registry (an inherited one works), reads and moves
  the traveller's position in the holon's own fluent graphs, and runs the lock and effect, resolved through the
  holon's named queries, over the holon's scope (Fuseki only).
- **Register, status and delete:** registration writes into the holon's first own reactor graph under
  `{holon}:portal:{id}` (409 `no_registry_graph` if it owns none) and replaces an id the holon already has;
  `boundary_shapes` must lie in the holon's scope (400 `graph_outside_holon`); status and delete act only on an
  own graph (409 `not_own_registry`).
- **Not done:** pipelines per holon are deferred and stay dataset-wide.

### 2026-12-03 (triggers belong to a holon, and sweeps visit holons)

- **The trigger routes and MCP tools take an optional `holon`** (`list_named_triggers`, `get_named_trigger`,
  `evaluate_named_trigger`, `reload_named_triggers`, `register_named_trigger`, `set_named_trigger_status`,
  `delete_named_trigger`). Without it nothing changes. With it the registry is the holon's merged view of its
  own `reactor` graphs, those it references and the dataset's `named-triggers`; each entry says which graph it
  came from and whether it fires for this holon (`firesHere`).
- **A holon's triggers fire only from graphs it owns.** An inherited trigger fires for its owner, so the
  firing ledger stays unambiguous. The condition and rule resolve through the holon's merged registries and run
  over the holon's scope (Fuseki only); a rule must write into an active graph the holon owns (400
  `target_outside_holon`; at firing, a failed firing that runs nothing). Only rule actions are supported in a
  holon (400 `holon_action_unsupported`); agent and fluent actions stay dataset-level.
- **Register, status and delete:** registration writes into the holon's first own reactor graph under
  `{holon}:trigger:{id}` (409 `no_registry_graph` if it owns none) and replaces an id the holon already has;
  status and delete act only on an own graph (409 `not_own_registry`). The firing definer must also still be
  able to read the holon's whole scope.
- **Sweeps and hooks visit holons.** After a write the dataset's triggers run as before, then each holon with a
  reactor graph whose scope reaches the graphs written (all of them when unknown); the fluent hook and the
  scheduler's temporal sweep visit every holon with triggers. A dataset with no catalog is unchanged.
- **Next:** portals (6d).

### 2026-12-03 (named rules can be found and run per holon)

- **The rule routes and MCP tools take an optional `holon`** (`list_named_rules`, `get_named_rule`,
  `run_named_rule`, `run_all_named_rules`, `reload_named_rules`). Without it nothing changes. With it the
  registry is the holon's: the rules in the `reactor` graphs it owns, then those it references, then the
  dataset's `named-rules`. A holon's rules and triggers share its reactor graphs. First definition of an id
  wins and shadowed ones are reported as warnings.
- **A holon run reads through the holon's graphs and writes only into its own:** the rule's CONSTRUCT runs
  against the holon's scope (Fuseki only), and a target that is not an active graph the holon owns, whether
  the rule's own or a `target_graph` override, is refused with 400 `target_outside_holon`. In `run-all` such a
  rule is reported in `errors` and the others run. A dataset rule seen through a holon therefore cannot be run
  from it.
- **Read gate:** as for named queries, a registry read that reaches a restricted holon's graph is a 403 unless
  the caller may read it.
- **Next:** triggers and trigger sweeps (6c), then portals and pipelines (6d).

### 2026-12-03 (named queries can be registered, found and run per holon)

- **Every named-query route and MCP tool takes an optional `holon`** (IRI or slug). Without it nothing
  changes. With it the registry is the holon's: the `named-query` graphs it owns first, then those it
  references, then the dataset registry. An id found in more than one keeps the first, and each shadowed
  definition is reported as a warning. List entries say which graph they came from.
- **`run_named_query` with a `holon`** runs a read against that holon alone, its own graphs and the ones it
  references (Fuseki only, as for scoped queries). `graph` must be one of them; a query's own `targetGraph`
  is used only when it lies inside the scope. An update names its own graphs, so `holon` only chooses where
  it is found.
- **`register_named_query` with a `holon`** writes into the holon's first own `named-query` graph under
  `{holon}:query:{id}` (an id it already registers is overwritten where it lives). A holon with no such
  graph gets a 409 telling you to add one with `add_holon_graph`. **`delete_named_query` with a `holon`**
  removes only from a graph the holon owns; an inherited or dataset query is refused (409) rather than
  deleted from under its owner.
- **Read gate:** a registry read reaches its graphs, so a caller who may not read a restricted holon (or one
  it references) gets a 403, checked on every request and not once per cached load.
- **Not yet:** rules, triggers, portals and pipelines are still dataset-wide (Phases 6b and 6c); read
  named-query bodies are still not gated at registration; the unscoped `run` is unchanged.

### 2026-12-02 (an existing dataset can be adopted as a catalogued holon)

- **`POST /catalog/adopt`** (administrators; MCP `adopt_catalog_holon`) catalogues a holon over graphs
  the dataset already has, in one write, with no data moved. With only a `slug` the holon owns the
  dataset's own scene, events, shape, named-query and trigger graphs (`event` and `fluent` share the
  events graph, as they do today). `roles` narrows that, `graphs` replaces or adds graphs for a role,
  and `restricted` adopts read-gated.
- **Why:** an adopted dataset can have queries scoped to it, reads restricted, an export of its own
  graphs, and subordinate holons pulled out of it with `extract`.
- **Refused:** a graph another holon owns (409, names the owner) and a bridge system graph (400: the
  registries, holons, catalog, ontology, taxonomy and audit graphs).
- **Not yet, and one thing to know:** a fluent declared only in the dataset holons graph cannot be
  written through the adopted holon, because that graph is a system graph no holon may own; copy the
  declaration into an adopted scene graph first. Legacy writes are unchanged. Existing subjects are
  not made parts of the adopted holon, and there is no un-adopt.

### 2026-12-02 (a subordinate holon can be extracted from a catalogued one)

- **`POST /catalog/holon/{id}/extract`** (administrators; MCP `extract_catalog_holon`) takes a
  `slug`, a list of `subjects` and optionally a `label`, `roles` and `inherit_references`. Every
  triple with one of those subjects moves from the parent's own scene graphs into the new holon's
  first scene graph, and the fluent ledger entries of any of them move into the new holon's fluent
  graph. Subject IRIs do not change.
- **It is one update.** The catalog entry, the move and the links are a single SPARQL Update, so a
  failure leaves the parent as it was. The new holon is `isPartOf` the parent and each moved subject
  `isPartOf` the new holon; the parent now lists the child as a neighbour. The new holon inherits the
  parent's read restriction and, by default, its references.
- **Refused:** a subject the parent does not describe (404), a blank-node object in a moved triple
  (409, nothing moves), ledger entries with no fluent graph to go to (409), a taken slug (409), a
  catalogued holon as a subject (400).
- **Not done:** event, shape, named-query and reactor graphs and transactions stay with the parent;
  fluent triggers do not fire; lifecycle is not consulted; no portal is left behind; there is no
  undo. Jena applying the update as one transaction is assumed, not run live.

### 2026-12-02 (queries, reads and exports can be scoped to one holon)

- **`/sparql/select` and `/sparql/construct` take `holon`** (and so do the `sparql_select` and
  `sparql_construct` MCP tools). The query runs against that holon's own graphs and the graphs it
  references and nothing else: a query naming no graph reads their merge, and naming any other graph
  matches nothing. The bridge sends the set as SPARQL Protocol parameters (`default-graph-uri`,
  `named-graph-uri`) rather than rewriting the query. An unknown holon is a 404; a store that cannot
  take those parameters (Fluree) is refused instead of run dataset-wide.
- **A holon can be restricted.** `POST /catalog/holon/{id}/read-access` (administrators; MCP
  `set_holon_read_access`, or `restricted` when creating) limits reads of its graphs to
  administrators, people the holon names with `holon:grantsRead`, and holders of a read delegation
  naming the graph. It applies to `/sparql`, `GET /graph`, `GET /holon`, projections and portals, and a
  holon that references a restricted holon's graph does not open it. The default is open, so nothing
  that was readable changes.
- **`POST /admin/dataset/export` and `export_dataset` take `holon`**: only the graphs the holon owns,
  with its slug, graphs and references in the manifest. Holon and whole-dataset exports are retained
  separately.
- **Not yet:** importing a holon export, gating the graphs a read named query reads (named queries run
  under the definer's rights), and a live-Fuseki run of the scoped-query behaviour
  (`tests/test_holon_scope_live.py` is there, skipped without `HOLONBRIDGE_TEST_FUSEKI_URL`).

### 2026-12-02 (a catalogued holon takes fluent writes and its own shapes)

- **Fluent updates can target a catalogued holon.** `POST /fluent/update`, `/fluent/transaction`,
  `GET /fluent/{id}/prior` and the `update_fluent`, `update_fluents` and `get_prior_fluent_value`
  MCP tools take an optional `holon` (IRI or slug). The ledger entry goes into the holon's first
  active `fluent` graph and the current value into its first active `scene` graph; nothing is
  written to the dataset-wide events or scene graphs. The operation mode is read from the holon's
  own, referenced and dataset ontology graphs. A holon that is not catalogued is a 404, one with no
  active fluent graph is a 409, and a write is never redirected. The caller needs write access to
  the holon's two graphs (or a holon-level grant) plus `sequences`. Without `holon` nothing changes,
  pinned by a golden file.
- **A value held outside the write graph is refused** instead of leaving two current values.
- **Writes into a holon's graphs are validated against merged shapes**: its own and referenced
  shape graphs plus the dataset shapes graph, so the bundled identity, delegation and fluent shapes
  still apply. An unparseable shapes graph refuses the write rather than validating against fewer.
- **Portals still govern a catalogued fluent**; the declaration is read from the holon's graphs.
- **Not yet:** a holon-scoped write lock (writes still serialise on the dataset lock), lifecycle
  changes for a catalogued holon (lifecycle is dataset-wide, so a catalogued holon is always
  effectively Active), holon-aware shape resolution in the scheduler, and the optional
  `split-fluents` migration.

### 2026-12-02 (a catalogued holon is read from its own graphs)

- **`GET /holon` and `get_holon` read a catalogued holon from its own and referenced graphs.** The
  holon's scene graphs (own first, then referenced) replace the dataset-wide holons and scene
  graphs as ground truth; persona overlays still sit above them. A holon whose content spans
  several scene graphs reads as their union, and what it inherits through a reference is
  overridden by its own value for the same predicate. As-of reads take fluent history from the
  holon's `fluent` graphs, the list-mode guard and boundary shapes use its graphs, and the
  frontmatter reports them under `catalog`. A holon with no catalog entry reads exactly as
  before.
- **`GET /graphs` marks graphs a holon owns** with `holon`, `holonRole` and `graphStatus`.
- **Not yet:** children held in other holons' graphs are not listed as neighbours, and lifecycle
  is dataset-wide, so lifecycle changes cannot be applied to a catalogued holon. (Writes now
  validate against merged shapes; see the Phase 4 entry above.)

### 2026-12-02 (any caller could read every graph through Jena's union graph name)

- **`GRAPH <urn:x-arq:UnionGraph>` is no longer cleared for ordinary callers.** Jena names the
  union of all named graphs `urn:x-arq:UnionGraph`, and a query through it reads every graph in the
  dataset. The per-graph read check saw that name as an ordinary IRI belonging to no persona, which
  it treats as always-readable ground truth, so any identified caller could read other people's
  private persona graphs, the audit graph and every holon's graphs. Any `urn:x-arq:` graph reference
  is now treated like `GRAPH ?g`: administrators may still read through it, everyone else is refused,
  and updates through it are refused to everyone. This covers `GRAPH`, `FROM`, `FROM NAMED`, `WITH`,
  the update verbs, the RDF 1.2 fallback scan and `GET /graph`. No live dataset has a union default
  graph, so a query naming no graph was never affected. Found while checking the holon catalog's
  Phase 0 assumptions. `/graph-op` and the Fluree lane were not checked separately.
  [PR #117](https://github.com/kurtcagle/holon-bridge-python/pull/117)

### 2026-12-02 (catalogued holons can be created, changed and written to)

- **`/catalog` routes and MCP tools create and manage catalogued holons.** `POST /catalog/holon`
  (`create_catalog_holon`) mints `urn:holon:{slug}-{uuid}` and declares its graphs in one
  atomic write; `GET /catalog/holons` and `GET /catalog/holon/{id}` (`list_catalog_holons`,
  `get_catalog_holon`) show each holon's graphs, references and read scope; graphs and references
  are added, retired and removed through further routes (`add_holon_graph`, `retire_holon_graph`,
  `add_holon_reference`, `remove_holon_reference`). Reads are open to any identified caller;
  every change is administrator-only and audited. Nothing is stored for a graph until it is
  first written to.
- **`POST /holon` can write into a catalogued holon.** `holon` (IRI or slug) plus `role` lands the
  DataBook in the holon's first active graph for that role; a named graph must belong to the holon.
  A write that cannot be placed in the holon is refused, never redirected to a dataset-wide graph.
  Without `holon` nothing changes, and writes still validate against the dataset's shapes graph.
- **A grant on a holon covers every graph it owns.** `holon:grantsWrite` / `holon:grantsReplace` on a
  catalogued holon allow writes and replaces on its graphs, including ones added later. Write still
  implies no replace, and the catalog graph itself stays administrator-only whatever grants exist.
  Plan and what moved to a later phase: `docs/architecture/holon-catalog-plan.databook.md`.
  [PR #115](https://github.com/kurtcagle/holon-bridge-python/pull/115)

### 2026-12-02 (a dataset can carry a holon catalog)

- **A new `catalog` graph declares catalogued holons and the graphs each one owns.** A holon can
  own any number of top-level named graphs per role (shape, scene, event, fluent, named-query,
  reactor) and can reference graphs it does not own through explicit, ordered edges, so
  inheritance is declared rather than implied. Holon IRIs are `urn:holon:{slug}-{uuid4}`; graph
  IRIs are `{holon}:g:{role}:{n}` with no dataset or bank segment, and ownership is read from the
  catalog, never parsed from an IRI. This is the foundation only: nothing routes through it yet.
  A dataset with no catalog resolves to an implicit root holon on today's dataset-wide graphs, so
  behaviour is unchanged. The catalog graph is writable only by administrators. New datasets get
  `shapes/catalog.ttl`, which targets `holon:CatalogEntry` so it never touches an ordinary
  `holon:Holon`. Design and phases: `docs/architecture/holon-catalog-plan.databook.md`.
  [PR #114](https://github.com/kurtcagle/holon-bridge-python/pull/114)

### 2026-11-17 (focus: which avatar you read as, and where it is)

- **`list_avatars`, `get_focus` and `set_focus` MCP tools, over `GET/POST /focus` and
  `GET /focus/avatars`.** A focus is an avatar plus an optional time; the place is read from
  the avatar's own focus fluents, not stored. What can take a focus is declared in the graph
  (`holon:Avatar`, `holon:FocusProperty`, `holon:focusWithin`, `holon:defaultAvatar`). The
  avatar is the explicit argument, else the caller's saved one, else the dataset's default,
  and the bridge refuses rather than guess when there is none or when two defaults are
  declared. The time is explicit, else saved, else now, read at each call. A saved focus is
  per person and dataset (`FocusStore`, `HOLONBRIDGE_FOCUS_STATE_FILE`), is resolved before
  it is saved, writes nothing to any graph and needs no write grant. An Inactive avatar is
  allowed, a Tombstoned one refused, a succeeded one followed to its successor. Not done:
  `get_holon` does not follow the focus yet. See
  `docs/architecture/holon-focus.databook.md`.

### 2026-11-17 (an ingested DataBook leaves a receipt the graph can react to)

- **`/ingest` of a DataBook now writes an `hb:Packet` receipt into a new `inbox` graph,
  and a named trigger can dispatch on it.** Until now the bridge read `graph.named_graph`
  and the first RDF block from a DataBook and discarded the rest, so processing was
  whatever the caller put in the request. After the payload lands (same ACL, SHACL gate and
  write lock as before), the bridge records a receipt: what it observed (sender, time,
  payload hash, landing graph) as facts, and what the document says about itself (`id`,
  `type`, `profiles`) as claims (`hb:declaredId`, `hb:declaredType`, `hb:declaresProfile`),
  then runs the post-write hook. A state trigger whose condition selects received packets of
  a profile runs a named rule, agent call or fluent update, so which handler runs is data in
  the graph, not code in `/ingest`. The header never names a handler.
- **A header's own RDF is quarantined.** A header with an inline JSON-LD `@context` is lifted
  with the existing safe path (remote contexts refused) into `urn:{dataset}:inbox:{id}:header`,
  never into `inbox`, so a header cannot forge a receipt. A lift that fails is recorded on the
  receipt and does not fail the ingest. A repeat of the same declared id and payload hash is
  recorded as `Duplicate` and not dispatched. The inbox is a receipt log: the bridge never
  changes a status.
- Raw Turtle and graph-to-graph ingests have no header and are unchanged. The response gains
  a `packet` object and the ingest message a `packet` stage. Three existing ingest tests that
  read the last push now filter out the inbox write. Design note for the HCG messaging team:
  `docs/architecture/packet-ingestion.databook.md`. [PR #103](https://github.com/kurtcagle/holon-bridge-python/pull/103)

### 2026-11-17 (a holon can be succeeded)

- **`POST /holon/succeed` (MCP `succeed_holon`) closes a holon and opens a successor that
  carries its final state.** The predecessor is made Inactive (or Tombstoned) first, so its
  fluents cannot move while they are read. The successor then gets the predecessor's
  outgoing triples, a fluent of its own for each of the predecessor's fluents, and each
  fluent's final value (every member of a list), written as new ledger assertions with
  `prov:wasDerivedFrom` to the originals. `hb:succeededBy` and `hb:predecessor` link the
  two. A holon with a successor cannot be reactivated, and a portal crossing into it lands
  on the end of its succession chain (the response carries `redirectedFrom`). If anything
  fails the successor is removed and the predecessor restored. It is not one atomic
  transaction: values go across in rounds (list members one per round), and the ledger
  entries of a rolled-back attempt stay. One-to-one, at most 20 values, blank-node triples
  not copied, incoming links not moved, one dataset.

### 2026-11-17 (a trigger can deactivate a holon)

- **A fluent-action trigger can now move a holon to a lifecycle state.** The action query
  may return `?holon` and `?state` (`Active`, `Inactive` or `Tombstoned`, optional `?reason`)
  instead of `?fluent` and `?value`. A lifecycle row is one more member of the firing's
  all-or-none transaction, so a firing can set a holon's final fluent values and deactivate
  it together; a holon already in the state is skipped. The definer needs write access to
  the holons graph (and the ontology graph the first time) as well as the usual three, checked
  at each firing. No new trigger kind, route or MCP argument. Portal effects do not take
  lifecycle rows.

### 2026-11-17 (an inactive holon can no longer be rewritten through the ingest paths)

- **A Turtle write or a SPARQL update that names an Inactive or Tombstoned holon, or one of
  its fluents, as a subject is refused with a 409.** The check sits in
  `write_turtle_to_graph`, so it covers `/holon`, `/graph/push`, `/ingest`, `/message/create`
  and trigger rule writes, and in `/sparql/update` for the subjects the update names outright.
  It also refuses any write that uses `hb:lifecycleStatus` or names a lifecycle fluent
  (`lifecycle_governed`), a `replace` of a graph that holds such subjects or any lifecycle state
  unless the payload carries every protected triple over unchanged, and a payload it cannot read (RDF 1.2) while any holon is inactive. This is not a seal: a
  SPARQL update whose subjects come from its WHERE clause, whole-graph operations, named-rule
  writes and `/graph-op` are not checked. See `docs/architecture/holon-lifecycle.databook.md`.

### 2026-11-17 (holon lifecycle: Active, Inactive, Tombstoned)

- **A holon can now be deactivated, tombstoned and brought back.** `POST /holon/lifecycle`
  (`set_holon_lifecycle` in MCP) moves a holon between `Active`, `Inactive` and `Tombstoned`;
  `GET /holon/lifecycle` (`get_holon_lifecycle`) reads the state. The state is a fluent
  (`hb:lifecycleStatus`, set-value), so every change is on the ledger with its valid time and
  reason. Any state may move to any other; a holon with no lifecycle fluent is Active. An
  Inactive or Tombstoned holon can be read but its fluents refuse changes (409
  `holon_inactive`) on `/fluent/update`, `/fluent/update-many`, a trigger's fluent action and a
  portal crossing; the lifecycle fluent itself can only be changed through the lifecycle route
  (409 `lifecycle_governed` elsewhere). A Tombstoned holon is left out of neighbour discovery
  unless `include_tombstoned` is set, and `get_holon` reports a `lifecycle` block. This is a
  fluent-level freeze only: `/ingest`, `POST /holon`, named-rule writes and raw SPARQL Update can
  still change an Inactive holon's structural triples, and succession (opening a successor
  seeded from the final fluent values) is not built. See
  `docs/architecture/holon-lifecycle.databook.md`.

### 2026-11-13 (fluent triggers apply their rows all-or-none)

- **The rows of an `on_fire_fluent_query` firing are now one transaction.** They used
  to be applied one at a time, so a failure part-way left the world half moved and the
  firing was recorded as `partial`. They now go through `update_fluents`: every row lands
  or none does, and a firing that cannot be applied is a `failed` one, retried on the
  next evaluation. The `partial` outcome is gone. Three constraints come with it: the
  rows of one firing share one valid time (give every row the same `?assertedAt`, or
  none; differing values are refused), a fluent may appear in only one row, and a
  firing is capped at 20 rows, down from 50. A portal-governed fluent is still refused.

### 2026-11-13 (hb:Portal: a door between holons, and multi-fluent transactions)

- **`hb:Portal` is a registered door between two holons, with a lock, an effect and an
  optional boundary check, crossed in one atomic transaction.** A portal names the holon
  a traveller leaves and the holon it arrives in, and the position property whose fluent
  says where a traveller is. `POST /portal` registers one (`register_portal` in MCP),
  `GET /portals` and `GET /portal/{id}` read them, `POST /portal/{id}/status` suspends or
  reactivates one, `DELETE /portal/{id}` removes it, and `POST /portal/{id}/traverse`
  (`traverse_portal`) crosses. A crossing checks, in order: the portal is Active; the
  traveller has exactly one position fluent of that property and it is at `from`; the
  lock (a named SELECT bound to the traveller as `focus`; open when it returns a row,
  unless `?open` or `?allowed` is false, with `?reason` passed back when it is shut);
  the optional `boundaryShapes` (SHACL shapes the traveller's `payload` Turtle must
  satisfy). It then moves the position fluent and applies the effect query's rows (same
  columns as a fluent trigger action) in a single transaction. The boundary stays the
  statement of what is valid inside a holon; the portal is the rule for moving between
  them, and may consult the boundary but not the reverse.
- **Registering a portal makes its position property portal-governed.** Direct
  `update_fluent`, `update_fluents` and fluent-trigger rows against a fluent of that
  property are refused (`409 portal_governed`), so the lock cannot be walked around. That
  is a property of the model, not a setting. Suspending a portal does not release the
  property; deleting it does. Past crossings stay in the ledger.
- **`update_fluents` / `POST /fluent/update-many`: several fluent changes, all or none.**
  The portal needed this and it stands alone. One conjunctive guard (each member's
  expectation, variables suffixed per member) is shared by a single ledger INSERT and a
  single scene DELETE/INSERT, so either every member lands or none does. The batch gets an
  `hevt:Transaction` record; each assertion carries `hevt:inTransaction`; a crossing adds
  `hevt:viaPortal` and `hevt:traveller`. A member may carry an `expect` precondition. At
  most 20 members. The pre-commit SHACL gate runs once over all members together.
  Needs the same three write grants as `POST /fluent/update`.
- **Limits worth knowing.** The lock is evaluated just before the transaction, not inside
  it, so a lock that reads state which another writer changes in between can be stale; the
  position change itself is guarded against `from`, so two crossings by one traveller
  cannot both succeed. Registering needs write on the portals graph and read on what the
  lock and effect queries read, and a lock query without a `focus` parameter is warned
  about because it answers the same for everyone. Tested on rdflib with pyshacl, not on a
  live Fuseki.

### 2026-11-13 (a trigger that changes fluents)

- **`on_fire_fluent_query` makes a trigger's action a set of fluent updates
  ([closes #86](https://github.com/kurtcagle/holon-bridge-python/issues/86)).**
  A trigger could fire a rule (Turtle into a graph) or call an agent, but could not
  say "when this holds, move that fluent". Register one with `on_fire_fluent_query`
  naming a SELECT whose rows are `?fluent`, `?value` and optionally `?operation`
  (default `Set`), `?isIri`, `?assertedAt` and `?description`. The query is bound to
  the focus if it declares a `focus` parameter. Each row is applied through
  `update_fluent` as the person who armed the trigger, so the compare-and-set, the
  SHACL gate and the ledger all behave as they do for a manual call. Rules that
  follow from that: the definer needs read access to the condition and the action
  query and write access to the events, scene and sequences graphs, re-checked at
  every firing like the other actions; the trigger must be `review_required=false`,
  because a fluent update cannot wait in the candidate queue (the loader skips a
  fluent trigger that does not say so); a trigger names exactly one of `on_fire`,
  `on_fire_agent` and `on_fire_fluent_query`. Rows are all checked before any is
  applied and capped at 20 a firing. (This entry originally described rows applied
  one at a time with a `partial` outcome; the next entry up replaced that with a
  single all-or-none transaction.) The updates do not themselves fire state triggers (the existing re-entrancy
  guard), so a chain of arrivals advances one step per evaluation. A fluent trigger is Edge-fired only: `fireMode EveryEvaluation` is refused at
  registration and skipped by the loader, because a repeated `Insert` is almost
  never intended. Evaluating one on demand needs the same three write grants as
  `POST /fluent/update`.

### 2026-11-13 (a wider, opt-in scope for the fluent SHACL gate)

- **`FLUENT_GATE_SCOPE=holder` lets a fluent gate shape see the holder, its sibling
  fluents and the new value's neighbourhood
  ([closes #88](https://github.com/kurtcagle/holon-bridge-python/issues/88)).**
  The pre-commit check validated only the fluent's own live assertion, so "a
  train's location must be a station on its own line" could not be a gate shape.
  With the new setting (`assertion` by default, which changes nothing), the
  scratch validation graph also carries: the triples of a node that links to the
  fluent (the holder); the holons triples of the fluent and its sibling fluents;
  the current scene values of both, taken from the scratch scene so they include
  this transition; and, when the new value is an IRI, that node's holons triples
  (one hop). Two costs, both deliberate: an update can be refused because of
  another fluent's value, and a violation already present in that neighbourhood
  blocks every update to its fluents until it is fixed, because the wider check
  is not delta-based. Shapes that name `GRAPH` are still refused. Verified on Jena
  Fuseki 5.5.0 with its SHACL service (`tests/test_fluent_gate_scope_live.py`,
  skipped without `HOLONBRIDGE_TEST_FUSEKI_URL`) as well as on rdflib and pyshacl.

### 2026-11-13 (state triggers can fire on every evaluation)

- **`hev:fireMode "EveryEvaluation"` on a trigger, default `"Edge"`
  ([closes #87](https://github.com/kurtcagle/holon-bridge-python/issues/87)).**
  A state trigger fired once while its condition held, so an always-true
  condition could not rebuild a projection after each write. In
  `EveryEvaluation` mode every matching focus fires on every evaluation. The
  previous evaluation's firings are stamped `hev:clearedAt` first, so the ledger
  keeps one live firing per focus and `_rearm` stays cheap. A `reviewRequired`
  trigger still stages no second candidate while one is Pending for that focus.
  Rule actions only: an `onFireAgent` trigger in this mode is refused at
  registration (and skipped with a warning if hand-written). `fire_mode` is on
  `POST /named-trigger` and the `register_named_trigger` MCP tool and is shown in
  the trigger summary. Tested on the in-memory ledger stub, not live Fuseki.

### 2026-11-13 (approving a candidate is validated like any other write)

- **`approve_candidate` follows `SHACL_REQUIRED` and `SHACL_DELTA`, and the approval
  body takes a `shapes_graph`
  ([closes #89's first half](https://github.com/kurtcagle/holon-bridge-python/issues/89)).**
  Before, approving a candidate merged its Turtle with no validation at all, and
  the REST and MCP routes had no way to ask for any. Now, with `SHACL_REQUIRED`
  on, an approval is checked against the dataset's own shapes graph exactly as
  `push_turtle` is, in delta mode unless `SHACL_DELTA` is off. The body (and the
  MCP tool) may name a `shapes_graph`; an empty string skips validation for that
  approval. A violation is a 422 and the candidate stays `Pending`. With
  `SHACL_REQUIRED` off, which is the default, nothing changes unless a
  `shapes_graph` is passed. Not done: `hb:validateWith` on a named rule, which
  validates a rule's output before it is written. Tested with the SHACL engine
  stubbed, so the real Jena path is not exercised here.

### 2026-11-13 (docs: the agent route, and mapping a domain onto the bridge)

- **Two documentation pages, no code:
  [`projection-to-reviewed-answer`](projection-to-reviewed-answer.databook.md) and
  [`domain-ontology-and-bridge-vocabulary`](domain-ontology-and-bridge-vocabulary.databook.md)
  (closes [#91](https://github.com/kurtcagle/holon-bridge-python/issues/91) and
  [#92](https://github.com/kurtcagle/holon-bridge-python/issues/92)).**
  The first joins the four features that carry a question to an outside agent and
  back (named projection, agent call, candidate, claim-check query), says the
  bridge does not run a model, and notes that approval is not a schema check on this
  version. The second sorts a domain model's ideas into built
  in, convention and the modeller's job, including `hevt:insertedAt` and the
  event-to-assertion link, which is a convention only. The claim-check query in
  the first page was run against a small rdflib graph; the agent and candidate
  routes were read, not run.

### 2026-11-13 (live test for transaction-time as-of reads)

- **`as_of_query`'s transaction-time clauses are now tested against real Fuseki:
  [PR](https://github.com/kurtcagle/holon-bridge-python/pulls).**
  PR #85 left the "a later assertion was already known" clause untested because
  rdflib mis-evaluates its nested `FILTER`. Six new cases in
  `tests/test_get_holon_asof_live.py` (a superseding entry not yet recorded is
  ignored, recorded it wins, no `inserted_at` is unchanged, an entry recorded
  after the asked moment is not shown; with and without a legacy first entry)
  pass on Jena Fuseki 5.5.0. No code change.

### 2026-11-13 (two clocks on a fluent: backdating and insertion time)

- **`update_fluent` takes `asserted_datetime` over REST and MCP, and every ledger
  entry now records when it was inserted:
  [branch `fluent-backdating-and-transaction-time`](https://github.com/kurtcagle/holon-bridge-python/pulls).**
  `asserted_datetime` (ISO 8601, no timezone means UTC) is valid time: when the
  fact was true, which a caller may backdate to record something learnt late. The
  bridge stamps `hevt:insertedAt` on every entry with the wall clock; the caller
  cannot set it. `get_holon`'s `inserted_at` now excludes entries inserted after
  it, and is exposed on MCP. Without `inserted_at` there is no transaction-time
  bound (it used to default to `observed_at`, which would now hide every entry
  written since). Entries from before this change have no `insertedAt` and count
  as known from the start. Not covered: the nested `FILTER` in the as-of query's
  "later assertion" clause is not tested here, because rdflib mis-evaluates it
  (see `tests/test_get_holon_asof.py`); that wants a live Fuseki test.

## Log

### 2026-11-09 (replace shrink guard)

- **A `mode=replace` that would leave under 10% of a graph is refused:
  [PR #84](https://github.com/kurtcagle/holon-bridge-python/pull/84).**
  On `/graph/push`, `/holon` and the MCP `push_turtle` and `create_holon` tools,
  a replace that would shrink a graph of 20 or more triples to under 10% of its
  size returns 409 `replace_would_shrink_graph` with the before and after counts,
  unless the caller sends `force_shrink=true`. Pipelines and triggers are not
  guarded. A replace response carries `triplesBefore` and `triplesAfter`. Fuseki
  store only.

### 2026-11-07 (env audit script)

- **`scripts/env_audit.py` lists a `.env`'s variables and finds orphans without
  reading values:
  [PR #82](https://github.com/kurtcagle/holon-bridge-python/pull/82).**
  Run it where the real `.env` lives; the report has names, descriptions and file
  locations only, and a test holds it to that with sentinel secrets. It sorts
  names into current (the Python code reads them, found by AST including helper
  functions), used only by scripts, orphan candidates, read-by-code-but-undefined,
  and documented-but-unread, and tags each name `generated` (a secret you can
  create yourself), `external` (a provider's credential, a path, a URL, a login or
  something that must already exist), `setting` or `unknown`: a guess from the name
  and how the code parses the value, with the reason in the JSON. "Orphan" means nothing in this repository refers to
  the name, so a variable used by Fuseki, ngrok or a launcher still needs a human
  check. A test also fails if `.env.example` documents a name nothing refers to.

### 2026-11-07 (JSON-LD input and output)

- **JSON-LD can be pushed and read:
  [PR #81](https://github.com/kurtcagle/holon-bridge-python/pull/81).**
  `POST /graph/push` takes `format: "json-ld"` (payload in `data` or `turtle`),
  `/sparql/construct` and `GET /graph` take `format=json-ld` with
  `jsonld_form` compact or expanded; MCP gains `push_json_ld` and `format` on
  `sparql_construct`. rdflib is the default engine; `JSONLD_OUTPUT_ENGINE=jena`
  asks Fuseki for `application/ld+json` and falls back to rdflib. Fuseki still
  receives only Turtle. Two defects in the old DataBook `json-ld` path are fixed
  with it: a remote `@context` was fetched by rdflib before authorisation and
  outside the egress policy (now refused; `JSONLD_FETCH_CONTEXTS=true` fetches
  through `FETCH_ALLOWLIST`), and named graphs were silently dropped (now
  refused). A document that converts to no triples is refused too, so a
  context-less `replace` push cannot erase a graph. RDF 1.2 triple terms cannot
  be written as JSON-LD (422). Not tested against a live Fuseki: the `jena`
  engine and Jena's JSON-LD writer.

### 2026-11-07 (dataset export as zipped TriG)

- **A whole dataset can be exported as one zipped TriG file and fetched on an
  expiring link: `POST /admin/dataset/export` / `export_dataset`.** Snapshots
  are a checkpoint on the bridge's own disk and nothing returns them, so they
  are lost with the host. An export is `{id}.trig.zip` (the TriG plus a manifest
  with a sha256) under `SNAPSHOT_DIR/{dataset}/exports/`, loadable by any
  triple store. Graphs are fetched as N-Triples and wrapped as text, never
  parsed, so RDF 1.2 passes through; blank-node labels are prefixed per graph so
  graphs that reuse `_:b0` do not merge; the default graph is included when it
  has triples. Admin on the dataset; an empty dataset is never exported;
  `EXPORT_MAX_BYTES` (200 MB) is enforced while streaming and a refused export
  leaves nothing behind. `list_exports` and `export_download_link` complete it.
  With `EXPORT_SIGNING_KEY` set, a response carries an HMAC-signed link that
  expires (`EXPORT_LINK_TTL`, 15 minutes by default) and needs no bearer token;
  every bad link is one 403 and is not audited, a valid download, an export and
  a link made are always audited. New `SNAPSHOT_MAX_AGE_DAYS` drops snapshots
  and exports older than that, never the newest. Not yet: restore from an
  export, a scheduled export, an automatic push off the host.

### 2026-11-05 (candidate decisions are recorded)

- **A candidate now keeps who decided it, when and why.** Approving or
  rejecting a candidate only overwrote `hev:candidateStatusValue`, so a
  decided candidate said nothing about the reviewer, the time or the reason
  (the write an approval triggers is audited separately, after the fact). The
  decision is now one guarded update that replaces the status and adds
  `hev:approvedBy` or `hev:rejectedBy` (the same terms the agent-call ledger
  uses), `hev:decidedAt`, an optional `hev:decisionReason` (up to 1000
  characters), `hev:decidedByReal` when an admin is acting as someone else, and
  a `hev:decisionId`. The update only matches a candidate that is still
  Pending and is read back, so two reviewers who both saw Pending cannot both
  record a decision: the second gets a 409. A bad reason or reviewer identity is
  refused before the approval's merge runs. `POST /candidate/{id}/approve` and
  `/reject` and the matching MCP tools take an optional `reason`; candidate
  listings and detail show `decidedBy`, `decidedAt`, `decisionReason` and
  `decidedByReal`. Candidates decided before this change have no record. Not
  changed: the approval's merge and the status update are still two steps, so a
  failure between them leaves a merged candidate Pending (the merge is additive
  and safe to repeat).

### 2026-11-01 (ingest from a URL: outbound policy)

- **`source_url` can no longer reach anywhere.** `POST /ingest` / the `ingest`
  MCP tool fetched any URL with redirects followed and no size limit, so a graph
  writer (or an LLM steered by a document) could aim the bridge at Fuseki, the
  cloud metadata address or the private network. The URL and every redirect hop
  now pass the webhook egress policy (https, public addresses, no credentials in
  the URL) unless `FETCH_ALLOWLIST` lists the host, in which case only listed
  hosts are reachable. The body is capped by `FETCH_MAX_BYTES` (default 10 MiB,
  after decompression), and errors name the kind of failure rather than the
  library's detail. **Breaking** for plain-`http`, private-address and
  `user:pass@` URLs. DNS rebinding is not closed (same limit as webhooks).

### 2026-11-01 (agent calls: scheduler gates and audit)

- **The scheduler's gates now cover agent calls.** The `agent-dispatch` job
  needs the new `AgentCall` action class on its persona whatever class the task
  declares (`POST /scheduler/task` requires the declaration), and the ODRL daily
  count bounds *calls sent* rather than firings: a firing sends no more than is
  left of the tightest task/persona limit, records it as `sched:units`, and a
  manual run does not draw on it. Behaviour change: `firings_today` now sums
  units (older records count as one).
- **Agent calls are in the audit graph.** `placed`, `approved`, `rejected`,
  `send`, `result`, `dispatch refused` and trigger refusals are written to
  `urn:{dataset}:audit` with the call, endpoint, actor, authoriser and body
  digest (never the body), and `GET /audit` returns `agent_call` and
  `agent_endpoint`. A call whose `send` entry cannot be written is not sent.
- **A bounded queue.** `AGENT_MAX_OPEN_CALLS` (default 200) caps open calls per
  endpoint: 429 from the route, `failed` firings for a trigger.

### 2026-11-01 (agent endpoints)

- **An outbound gateway for external agents, with two human gates.** New
  registry `hb:AgentEndpoint` (`urn:{dataset}:agents`) and ledger `hb:AgentCall`
  (`urn:{dataset}:agent-calls`); routes `/agent-endpoint(s)`, `/agent-call(s)`
  and MCP tools `register_agent_endpoint`, `request_agent_call`,
  `approve_agent_call`, `retry_agent_call` and friends. A call is recorded with
  the exact request body and sends nothing until a person approves it; the
  agent's reply is a 200 JSON object whose optional `turtle` is staged as a
  candidate (`hb:proposedByAgentCall`), never written. Sends are at most once per
  approval (claimed under the write lock before any bytes leave) with an
  explicit retry under the same `Idempotency-Key`.
- **Credentials by reference only.** An endpoint names `env:HB_AGENT_...`; the
  prefix is enforced (`AGENT_CREDENTIAL_PREFIX`) and an endpoint with a credential
  must be on `AGENT_ALLOWLIST`, so registering one cannot be used to read an
  unrelated secret or send it to a host the operator did not name. Optional HMAC
  body signing. The egress policy is the webhook one under its own setting and
  is re-checked at every send.
- **Usable from triggers and pipelines.** A trigger may name `onFireAgent`
  instead of `onFire`; its calls are placed as the person who armed it (and
  stop when that person loses access), and wait for a person unless both the
  trigger's `reviewRequired` and the endpoint's `callReview` are false, in which
  case they are queued for the new `agent-dispatch` maintenance job. A pipeline
  `agent` stage places a call as whoever ran the pipeline and ends `Deferred`.
  Deferred to the next slice: scheduler action-class/ODRL gating and the unified
  audit record for agent calls.

### 2026-11-01 (post-write trigger hook)

- **State triggers now fire after every write path, not just fluent
  transitions.** `push_turtle`, `/ingest`, `create_holon`, `approve_candidate`,
  `POST /sparql/update`, `DELETE /graph`, `POST /graph-op`, running a named rule
  or named update, and scheduler tasks that write all evaluate state triggers
  once the write has committed (after the write lock is released; failures are
  swallowed; writes made by a firing do not re-enter the evaluator).
  Bookkeeping-only writes (registries, ledger, candidates, projection state) are
  skipped. Bridge behaviour change: a deployment with state triggers will now see
  them fire on writes that used to leave them idle.
- **`watchedPredicate` narrowing is real.** The predicates a write touched are
  derived from the Turtle or the SPARQL update's templates, and anything that
  cannot be accounted for completely counts as unknown and narrows nothing.
- **A trigger's definer is re-checked at firing.** Registering or activating a
  trigger records `hev:armedBy`. When it is about to fire, that person's access
  is checked again; if it is gone the focus is skipped
  (`skipped-definer-unauthorised`), nothing is written to the ledger, and it
  fires normally if access returns. Verdicts are cached for 30 seconds. New
  setting `TRIGGERS_REQUIRE_DEFINER` refuses to fire triggers with no recorded
  definer; off by default so hand-authored triggers keep working.

### 2026-11-01 (trigger registration)

- **Triggers can now be registered, re-statused and deleted through the
  bridge: `POST /named-trigger`, `POST /named-trigger/{id}/status`,
  `DELETE /named-trigger/{id}` (MCP: `register_named_trigger`,
  `set_named_trigger_status`, `delete_named_trigger`).** Previously a trigger
  could only be installed by pushing hand-authored Turtle. A trigger acts later
  as the bridge with nobody calling it, so registration checks that the caller
  could do what it will do: write on the registry; a reachable SELECT condition
  and CONSTRUCT rule that the caller may read; write on the candidates graph
  for a reviewed trigger, or write (and replace, for wholesale rules) on the
  rule's target graph for an auto-executing one. Re-activating re-checks.
- **Manual trigger evaluation is scoped and gated.** `POST
  /named-trigger/{id}/evaluate` ran every Active trigger of the same kind and
  filtered the answer, so evaluating one fired the others. It now runs only
  the one trigger, and needs the write access a firing exercises.

### 2026-11-01

- **Projection and scheduler routes are now access-controlled.** Both were
  gated by the bearer token alone: a token holder could register a projection
  hook with any scope and any webhook endpoint and read the dataset out through
  it, or create and fire a scheduler task that runs with the bridge's own
  authority. Every projection route now needs a resolved identity; operating
  hooks needs `holon:grantsWrite` on the dataset's projections graph, deleting
  one needs `holon:grantsReplace`, and a hook's scope must be readable by the
  caller (same graph-level check as an ad-hoc query; named-query scopes must be
  reachable from the caller's persona). The scheduler routes are admin-only,
  reads included, and refuse a request aimed at a dataset other than the admin
  dataset.
- **Webhook delivery has an egress policy (`WEBHOOK_ALLOWLIST`).** Default:
  `https` only, no URL credentials, every resolved address public, redirects
  not followed; checked at registration and again at each send. **Breaking**
  for hooks that deliver to plain-`http` or private targets: list those hosts
  in `WEBHOOK_ALLOWLIST`. DNS rebinding is a documented residual risk.
- **Triggers re-arm on the falling edge.** A fired (trigger, focus) pair used
  to be recorded forever, so it could never fire again. A focus that stops
  matching is now stamped `hev:clearedAt` (superseded, not deleted) and fires
  again if it matches later; a new proposal is not stacked on a still-Pending
  candidate for the same focus. Also fixed: a candidate's
  `hev:proposedFromFiring` pointed at an IRI that was never recorded.
  [PR #73](https://github.com/kurtcagle/holon-bridge-python/pull/73)

### 2026-10-27

- **A dataset can now be created through the bridge: `POST /datasets` /
  `create_dataset`.** Persistent (TDB2) or in-memory, via Fuseki's admin API;
  create only, with no drop route or client method (a test fails if one
  appears). Gated by a new `DATASET_CREATORS` list, separate from
  `DATASET_CLAIMANTS` and empty by default, and by the same *established
  identity* standard as claiming, so the legacy shared token and an open
  deployment can never create one. The caller becomes the new dataset's owner
  unless `claim` is false. Names are strict (lower-case, no dots, reserved
  names refused, existing names compared case-insensitively), `kind` is
  required rather than defaulted, and `MAX_DATASETS` (default 50) caps what the
  server will host. A successful creation is always audited. This reverses the
  earlier stance that dataset creation stays outside the bridge, now that
  per-caller identity reaches the REST layer. Not covered: dropping a dataset,
  and writing `bankScopedDatasets` to `config.json` -- declare a dataset there
  before its first write.
- **Snapshots are now kept as a history: the newest `SNAPSHOT_KEEP` (default
  5), listed by `list_snapshots`, restorable by id.** Each `snapshot_dataset`
  adds a timestamped snapshot under `SNAPSHOT_DIR/{dataset}/{id}/` instead of
  replacing the previous one, and removes the oldest beyond the limit only
  after the new one is safely written, so a good earlier state survives a bad
  write. `GET /admin/dataset/snapshots` lists them (metadata only, same gate as
  restore) and `restore_dataset` takes an optional `snapshot` id, defaulting to
  the newest. It works on a persistent dataset too, as a bridge-side copy,
  though restore still only fills an empty dataset (checked live on a
  persistent dataset: the snapshot is taken, a restore into it is refused).
  A snapshot written by the first release is migrated into the new layout on
  first use. Not a backup system: it reads the whole dataset through the
  bridge's memory, so `SNAPSHOT_MAX_BYTES` (50 MB) still applies per snapshot.
- **A dataset can be snapshotted before a Fuseki restart and restored after:
  `POST /admin/dataset/snapshot` / `snapshot_dataset` and `POST
  /admin/dataset/restore` / `restore_dataset`.** For in-memory datasets, which
  come back from a restart empty. A snapshot writes each graph to a Turtle file
  plus a manifest under `SNAPSHOT_DIR` (off unless set); restore puts them back
  into an empty dataset, ownership included. Snapshot needs admin on the
  dataset; restore needs the `DATASET_CREATORS` gate (an empty dataset has no
  admin) and never overwrites. An empty dataset is never snapshotted, so one
  taken after a restart cannot replace a good one; the audit graph does not count
  as content and is merged on restore; `SNAPSHOT_MAX_BYTES` (50 MB) caps the
  size; graphs are never parsed, so RDF 1.2 passes through. A checkpoint, not a
  backup system: use a persistent dataset for anything that must not be lost.
  Both are always audited. Checked live on 2026-10-27: a `memory` dataset
  (ownership, seeded shapes, a data graph, the audit graph) was snapshotted,
  Fuseki was restarted, the dataset came back empty, and `restore_dataset`
  put all four graphs back with the owner role and data intact; the restored
  shapes still rejected a violating payload. The directory is created on the
  first snapshot.
- **An in-memory dataset can be restored after a Fuseki restart: `POST
  /admin/dataset/shapes` / `seed_dataset_shapes`.** Checked live: a `memory`
  dataset comes back after a restart with its `shacl` endpoint but empty, so
  its seeded shapes and its owner are gone, and a SHACL-gated bridge rejects
  every write to it with no way to push the shapes through the gated routes.
  The new route puts the bundled shapes back into the active dataset, and with
  `claim=true` makes the caller its owner again. It only fills an empty shapes
  graph (never overwrites), is gated by `DATASET_CREATORS` like creation, and
  is always audited. The create response for a `memory` dataset now warns that
  a restart empties it and names this tool. Checked live on 2026-10-27 on an
  emptied `memory` dataset: the shapes and the owner role were restored in one
  call.
- **A created dataset gets a SHACL endpoint, after a Fuseki restart.** Fuseki's
  admin API can only create a dataset from a fixed template, and no longer
  accepts an uploaded service configuration (it could read any file on the
  server), so a dataset made through it has no `/shacl` endpoint and a
  SHACL-gated bridge cannot write to it. When `FUSEKI_CONFIG_DIR` is set, the
  bridge now appends a `shacl` endpoint to the configuration file Fuseki wrote
  for the new dataset, leaving the rest of the file untouched, and reports
  `restartRequired`. `shaclEnabled` is read back from Fuseki, so it stays false
  until the restart. Without the setting the dataset is still created and
  `shaclConfigError` says why it has no endpoint. The bundled
  identity/delegation/fluent shapes are seeded into the shapes graph at once
  (`shapes=false` to skip). Checked live on 2026-10-27: Fuseki rejects an
  uploaded service configuration (the reason for this design); the file is
  `{name}.ttl`; the appended endpoint is accepted; after a Fuseki restart the
  dataset lists `shacl` among its services, validates against its seeded
  shapes (a violating payload is reported, a conforming one passes) and a
  gated `push_turtle` rejects the violation (422) and accepts the conforming
  write. The restart cannot be avoided: Fuseki reads service configuration
  only at startup, so create several datasets, then restart once. In-memory
  datasets were checked the same day (see the entries above).

### 2026-10-26

- **The MCP has a token of its own; the claim route audits a 409 as a refusal and returns 404 for an unknown dataset.**
  The MCP read only `BEARER_TOKEN`. Once the REST bridge moves to
  `PROXY_TOKENS`, the MCP (a proxy) cannot share the legacy token under
  one-token-one-role, and a token supplied under any other name was ignored:
  the MCP sent no `Authorization` header and every call failed with
  `401 missing bearer token`, with nothing to say why. It now reads
  `HOLONBRIDGE_MCP_TOKEN` first and falls back to `BEARER_TOKEN`, so existing
  single-token setups are unchanged. A blank value counts as unset, so a shared
  `.env` carrying `BEARER_TOKEN=` cannot hide the MCP's own token. Startup logs
  which variable supplied the token (never its value), or a warning when there
  is none. On `POST /admin/dataset/initialise`, a 409 is now audited as
  `denied` with its code as the reason, so it survives the `denials` audit
  level; a 409 on any other route is unchanged. The route also returns
  `404 unknown_dataset` when the backend does not host the dataset, instead of
  an opaque backend error. That check runs after eligibility, so an ineligible
  caller still gets the plain 403 and cannot use it to ask which datasets
  exist, and it is skipped when Fuseki's `/$/datasets` admin API is
  unavailable. `DATASET_CLAIMANTS`, the one-token-one-role startup rule, and
  the fact that a real environment variable beats `.env` are now documented in
  `.env.example` and the README. Checked live on a development bridge: the MCP
  authenticates with its own token, a claim on a claimed dataset gives the 409,
  and it is recorded as `denied`. The 404 was tested against stubs only
  ([#61](https://github.com/kurtcagle/holon-bridge-python/pull/61)).

### 2026-10-25

- **Fluent transitions now refuse a shapes graph with a graph-crossing constraint.**
  The guard from issue #2 (a `sh:select`/`sh:ask` that references `GRAPH` is
  refused, because Jena validates one flat graph and would silently conform)
  covered `push_turtle`, `/validate`, the pipeline stage and the scheduler, but
  not the fluent pre-commit check, which validates through the client directly.
  On a gated dataset such a constraint passed every fluent transition silently;
  `update_fluent` now raises a `FluentError` naming the shape. The README
  documents the flat form for a per-graph singleton constraint, which is what
  the original use case needed. Follow-on for constraints that genuinely span
  graphs: #60
  ([#59](https://github.com/kurtcagle/holon-bridge-python/pull/59)).

- **Owner role, and an in-band, allowlisted dataset claim.**
  A new reserved `owner` role sits above `admin`: owner implies admin (every
  admin check passes for one), and once a dataset has an owner **only an owner
  may grant, revoke or deactivate `admin` or `owner`** -- an admin keeps every
  other power. This is a behaviour change: before, any admin could create or
  remove any other admin. A dataset with no owner behaves as before, and
  `owner` is never grantable by a non-owner. The last owner cannot be removed;
  ownership moves by granting a second owner and revoking the first. The gate
  checks the real caller, so an admin cannot climb by `act_as`-ing the owner.
  New `POST /admin/dataset/initialise` (MCP tool `initialise_dataset`) makes
  the caller the first owner of a dataset with no owner or admin, and creates
  its Home if absent. Only an identity-bound token, or a trusted proxy's
  asserted identity, that is also listed in the new `DATASET_CLAIMANTS` setting
  may use it; a legacy shared token or an open deployment never can, and an
  empty list (the default) turns it off. The check and the grant are one SPARQL
  update, so two concurrent claims cannot both win, and the claim is always
  audited. A caller with no Person on an unclaimed dataset now gets
  `code: dataset_unclaimed` (a cue for the client to ask the person), but only
  if they could act on it. `holonbridge-bootstrap-admin` and the start scripts
  now default to `--role owner`; the new `--grant-existing` flag gives a dataset
  that predates the owner role its first owner. Closes #57
  ([#58](https://github.com/kurtcagle/holon-bridge-python/pull/58)).

### 2026-10-21

- **SHACL context: a `taxonomy` graph role, merged into the validation context beside the ontology.**
  A shape that checks a value against a controlled vocabulary (`sh:class
  skos:Concept`, concept-scheme membership, a `sh:node` into a concept shape)
  has the same problem the context pack was built for: validated against the
  data graph alone it cannot see the concept. Taxonomies get their own graph,
  `urn:{dataset}:taxonomy`, rather than living in the ontology graph, because
  they change at a different rate, are edited by different people, and should
  be grantable, versionable and replaceable on their own.
  `Conn.validation_context_graphs` is now `(ontology, taxonomy)`. Like the
  ontology, the taxonomy is read-only context: `ADD`-ed to the scratch copy,
  never written to, chosen by the dataset and never by a request.
  **No behaviour change for a dataset with no taxonomy graph** (`ADD SILENT`
  of an absent graph is a no-op), and the ordinary `shacl` graph is still
  validated against the target alone. Cost to be aware of: every validated
  write copies the context graphs into a scratch graph (twice in delta mode),
  so a very large taxonomy makes writes slower; not measured here. Shapes that
  need the taxonomy belong in `shacl-context`.
  ([#54](https://github.com/kurtcagle/holon-bridge-python/pull/54))

### 2026-10-07

- **Security: identity-bound bearer tokens -- the credential, not a header, decides who the caller is.**
  `require_animus` took the caller's identity from the `x-holon-animus-id`
  header and the only credential was one shared `BEARER_TOKEN`, so whoever
  held that token could send any identifier -- an admin's included -- and be
  that Person. New settings: `IDENTITY_TOKENS`
  (`token=identity` pairs; a request bearing one IS that identity and a header
  naming anyone else is a 403, the type header is ignored), `PROXY_TOKENS`
  (a trusted proxy such as the MCP remote may still assert the identity it has
  verified via OAuth; point the MCP process's own `BEARER_TOKEN` at one), and
  `ALLOW_LEGACY_BEARER` (default `true`). **No behaviour change on upgrade:** the
  shared token keeps its old meaning until a deployment sets
  `ALLOW_LEGACY_BEARER=false`. Misconfiguration (a token in two roles, a
  token under 24 characters, a malformed pair) refuses to start. Tokens are
  compared against every configured value with no early exit. Review follow-ups
  (same PR): `require_animus` now depends on `require_auth` itself, so there is
  no "classification missing, assume legacy" fallback (an unrecognised kind is a
  500, never a downgrade); `ALLOW_LEGACY_BEARER=false` with no identity or proxy
  token configured refuses to start; and **every audit entry records the token
  kind** (`hb:tokenKind`: `identity`, `proxy`, `legacy` or `open`), also returned
  by `GET /audit` as `token_kind` -- that is the field that tells a bound
  identity from one the caller merely asserted in the header. Bound tokens always
  resolve as a `GitHubIdentity`, so a service account must exist in the dataset
  as a Person with that identifier (documented in `.env.example`). The new tests
  run the real app and assert which external id the bridge *looked up*; each
  fix has a mutation (binding disabled, legacy flag ignored, fallback restored,
  startup check removed, audit field dropped) that fails them. Not covered here:
  per-token rotation or expiry (tokens are static config, like `BEARER_TOKEN`).
  [PR #51](https://github.com/kurtcagle/holon-bridge-python/pull/51)

### 2026-10-04

- **Fixed a Jena `ARQInternalErrorException: Peek iterator is already empty` crash in `find_delegation`.** Reproduced live against real Fuseki (not just the rdflib test harness, which cannot see this -- it's a Jena-specific ARQ optimizer bug): a 500 on every `check_write`/`authorize_query` call for an identity with no `grantsWrite`, whenever delegation lookup falls through to this function on a dataset with zero matching `holon:Delegation` triples for the bound pattern -- the common case, not an edge case. Took three rounds to actually fix, each one found by testing against the real shape `check_write` uses rather than trusting the previous round's fix: merging two `FILTER NOT EXISTS` clauses into one via `UNION` fixed the no-target case but not the with-target case every real write check hits; merging `holon:delegatedGraph` into the main predicate chain and swapping a `FILTER` equality on `?delegator` for `VALUES` each independently fixed their own isolated case but still crashed combined -- none of the SPARQL-level rewrites composed. Landed on replacing the one correlated query with the simplest possible candidate query (delegate + permission only, no `FILTER`/`FILTER NOT EXISTS`/`VALUES` beyond the plain join -- confirmed safe in every shape tried) plus validity-window, revocation, delegator-status and target/delegator narrowing in Python. Verified against the real running service, not just SPARQL in isolation: an unprivileged write attempt now returns a clean `403` instead of a `500`; a real delegation inserted the same shape the `/delegation` route produces lets the write through with correct attribution (`"delegated write from <delegator>"`). Full test suite unchanged (91 delegation tests passing; two pre-existing unrelated failure clusters confirmed present before this change too, not caused by it). [PR #43](https://github.com/kurtcagle/holon-bridge-python/pull/43)

### 2026-09-30

- **Fluent updates: a transition is confirmed by its own ledger entry.**
  `update_fluent` confirmed a transition by comparing the scene graph's
  current assertion with its own, which was wrong three ways: list-mode
  fluents never have one, so every `ListInsert`/`ListRemove` wrote its member,
  failed to confirm and looped to the attempt limit (8 ledger entries, then an
  error); a third writer landing between a transition's commit and its read-back
  made the winner retry and apply its operation a second time (an `Insert` delta
  counted twice); and `newValue` could be someone else's value. Since #41 the
  ledger entry exists exactly when the transition fired, so confirmation now asks
  the ledger for the transition's own entry. A `ListRemove` of a non-member is
  refused up front, and `POST /fluent/update` now returns 409 instead of a bare
  500 when the id minter exhausts its retries, as `/sequence/mint` does.
  Tested against rdflib's SPARQL engine, not Jena: 8 of 9 new tests fail on the
  previous code.
  [PR #42](https://github.com/kurtcagle/holon-bridge-python/pull/42)
- **Fluent updates: a lost race no longer leaves an orphan ledger entry.**
  `update_fluent` runs a ledger append and a scene update in one request. The
  scene update was a compare-and-set, but the ledger append beside it was an
  unconditional `INSERT DATA`: when two transitions on one fluent read the same
  current value, the loser's scene update correctly did nothing while its
  ledger entry still landed, leaving the fluent with two live
  `StateAssertion`s -- the condition `holon:StateAssertionNonOverlapShape`
  exists to forbid. The ledger append now carries the same `WHERE` guard as the
  scene update, so a loser writes neither half and retries as before, and the
  pre-commit trial is confined to its scratch copies. The tests run the real
  `update_fluent` against a real SPARQL engine (rdflib, not Jena): 5 of 9 fail
  on the old code and all pass now. **This does not repair existing data**; the
  PR carries a query for finding fluents that already have more than one live
  assertion. Two adjacent problems were found and deliberately left alone:
  list-mode operations can never confirm (8 ledger entries, then an error), and
  a possible double application under three-way interleaving.
  [PR #41](https://github.com/kurtcagle/holon-bridge-python/pull/41)
- **SHACL: a second, ontology-aware shapes graph.** Jena validates one flat
  graph, so a shape that needs the ontology visible -- a constraint over a
  property *classified* there, or a `sh:class` check against a class declared
  there -- was either vacuous (no focus node in the data graph) or wrong (a
  false violation on every correct node). A dataset may now keep
  `urn:{dataset}:shacl-context` (new graph role `shacl-context`), validated
  against the target **merged with the dataset's ontology** in a scratch copy;
  the ordinary `shacl` graph is unchanged. When a write names no
  `shapes_graph` of its own, both packs run and either can return a 422, each
  result tagged with its `pack`. Context is added after any reduction rule,
  and in delta mode the baseline is built with the context too, so a violation
  the ontology itself carries is never blamed on the payload. `POST /validate`
  and MCP `validate_turtle` gain `context` (default on, mirroring the write
  path) and `merge_context`. A dataset with no context shapes behaves exactly
  as before. Measured on the Bridgerton data: the holons graph alone gave 0
  violations for a planted bad write and 25 false ones for correct fluents;
  with the ontology merged in it caught the planted write and the 25 went
  away. Not fixed here: `POST /validate` has no identity check (see the PR).
  [PR #40](https://github.com/kurtcagle/holon-bridge-python/pull/40)
- **`get_holon` can now read as of a past time, and the as-of read stopped
  misleading.** The MCP `get_holon` tool gains `observed_at` (ISO 8601), so an
  LLM client can ask what a holon's fluents were worth at a given moment;
  until now only the REST route could. Three things in that path were wrong
  and are fixed: the frontmatter `scope` listed the caller's persona scope
  although an as-of read never uses it (it now names the graphs actually
  read, with `neighbourScope` for the neighbourhood queries and a note saying
  the read is ground-truth only); a holon with a list-mode
  (`holon:ListAccumulator`) fluent is refused with a 400, because its history
  is one member per event and the projection would have shown the last member
  as the whole set; and a timezone-naive `observed_at` is now read as UTC,
  because against the stored timezone-aware values a naive timestamp within
  14 hours of an assertion made Fuseki return **no fluent value at all**,
  silently. `inserted_at` is deliberately not exposed on MCP: nothing writes
  `hevt:invalidatedAt` and the insertion time is not consulted, so it would
  be inert. Verified against Jena Fuseki 5.5.0 (see
  `tests/test_get_holon_asof_live.py`).
  [PR #37](https://github.com/kurtcagle/holon-bridge-python/pull/37)
- **Security fix: raw SPARQL could reach graphs the ACL never checked.** A
  caller with no grants could write to a graph through `INSERT { GRAPH ?g ...
  } WHERE { VALUES ?g { <g> } }`, and the old check reported "references no
  graph" -- so allowed -- for `GRAPH ?g` however `?g` was bound, `FROM` /
  `FROM NAMED`, `WITH`, `USING`, and `DROP` / `CLEAR` / `CREATE` / `COPY` /
  `MOVE` / `ADD` / `LOAD`. New `acl.analyse_graph_refs` classifies every graph
  position (concrete, wholesale, dynamic) and new `acl.authorize_update`
  applies the rules: wholesale operations need `grantsReplace`; default-graph
  writes and `LOAD` are admin-only; a dynamic position (`GRAPH ?g`,
  `SERVICE ?v`, `DROP ALL`) is refused to non-admins for reads and to
  **everyone, admins included,** for updates, because the audit graph's
  per-graph protection cannot see through an update that names no graph.
  **Behaviour change:** non-admin queries using `GRAPH ?g` now return 403,
  and admins can no longer run `DROP ALL` or an update with `GRAPH ?g`; name
  the graphs. Restricting `GRAPH ?g` to the graphs a caller may read (via
  `FROM NAMED`) is left as a later hardening item.
  [PR #34](https://github.com/kurtcagle/holon-bridge-python/pull/34)
- **Audit: who may turn it down, and how.** A live test showed an admin could
  silence the log with one plain SPARQL update to the `meta` graph, and that
  update went unrecorded. The setting now lives in a bridge-owned graph,
  `urn:{dataset}:audit:config`, protected exactly like the audit graph:
  nobody can write it through the API, admin included, so the audited
  `/audit/*` routes are the only way to change it. `POST /audit/level` has a
  floor of `mutations` (accepts `mutations`, `standard`, or `default` to clear
  the override); `off` and `denials` are refused. Going lower is either a
  **time-boxed suspension** (`POST /audit/suspend`, reason mandatory, at most
  240 minutes, reverts on its own, start and end both recorded;
  `POST /audit/resume` ends it early) or a **permanent operator decision** in
  the bridge's environment (`HOLONBRIDGE_AUDIT_LEVEL`, and new
  `HOLONBRIDGE_AUDIT_LEVELS=dataset=level,...`). New MCP tools `suspend_audit`
  and `resume_audit`. **Behaviour change:** `set_audit_level('off')` now
  returns a 400, and `GET /audit/level` returns `effective`, `api_level`,
  `operator_level` and `suspension`. Also fixed: `GET /audit` never returned
  `hb:reason`, so refusal reasons and change notes were stored but invisible;
  it now returns them as `note`.
  [PR #33](https://github.com/kurtcagle/holon-bridge-python/pull/33)
- **Security fix: `GET /graph?iri=` now requires an identity and applies the
  `/sparql/select` read rules.** It previously had no identity check at all,
  so anyone holding the shared bearer token could read any graph in full --
  other people's private persona graphs, delegations, grants and the audit
  log. A persona graph now needs a `ReadGrant`, an admin bypass or a read
  delegation; the audit graph is admin-only; ground truth stays readable by
  any identified caller. **Behaviour change:** callers sending only the
  bearer token now get a 401. A refused read is audited with its reason, and
  a read of another person's private graph is recorded as a security read.
  `GET /graphs` (names and counts only) is unchanged.
  [PR #32](https://github.com/kurtcagle/holon-bridge-python/pull/32)
- **Audit log.** The bridge now records who did what, under what authority,
  and what it refused. One ASGI middleware (`holonbridge/audit.py`) captures
  every mutation, every 401/403 and -- at the default `standard` level --
  "security reads" (a read under `act_as`, `GET /holon?on_behalf_of=`, or of
  another person's private persona graph). Entries carry the acting person
  (and the real person behind an `act_as`), the target graphs, the write
  mode, what authorised the write (grant, delegation or admin bypass) and
  the reason for any refusal. Payloads are never stored, only a `sha256`
  digest and a size. Entries live in `urn:{dataset}:audit`, in an
  `hb:AuditEntry` vocabulary kept separate from `hev:AssertionEvent` domain
  events. **Nobody can write that graph through the API, admin included**
  (`acl.check_write`/`check_replace` refuse it before the admin bypass), and
  only admins can read it, through the new `GET /audit`, `GET /audit/level`,
  `POST /audit/level` and the `list_audit` / `get_audit_level` /
  `set_audit_level` MCP tools. Per-dataset levels `off` < `denials` <
  `mutations` < `standard`; a level change is always recorded. Fails open
  (a failed audit write is logged, never fails the request). See the PR for
  the known gaps. [PR #31](https://github.com/kurtcagle/holon-bridge-python/pull/31)
- **Delegation follow-ups.** `POST /admin/person/deactivate` now revokes
  every still-live delegation the Person gave or received, in the same
  atomic update, and returns them as `delegations_revoked`; reactivating a
  Person does not revive them. `write_turtle_to_graph` (and so
  `/graph/push`, `POST /holon`, `/message/create`) now reports
  `authorisedBy` / `authorisedReason` in its response, so a delegated write
  is distinguishable from the owner's own.
  [PR #30](https://github.com/kurtcagle/holon-bridge-python/pull/30)
- **MCP `get_holon` and `sparql_construct` return `str | dict`.** A refusal
  (for example a 403) used to fail FastMCP's output validation and surface as
  an opaque "Input should be a valid string" error instead of the bridge's
  reason. [PR #28](https://github.com/kurtcagle/holon-bridge-python/pull/28),
  [PR #29](https://github.com/kurtcagle/holon-bridge-python/pull/29)

### 2026-09-29

- **Delegation: a Person can share their own persona graphs with another
  Person, revocably, without impersonation.** New `holonbridge/delegation.py`,
  `holonbridge/routes/delegation.py` (`POST /delegation`,
  `POST /delegation/revoke`, `GET /delegation`), `shapes/delegation.ttl`, and
  the `create_delegation` / `revoke_delegation` / `list_delegations` MCP
  tools. A `holon:Delegation` is a stored, time-boxed record naming the
  delegator, delegate, persona, the exact graphs covered and the
  permissions (`read`, `write`); `acl.check_write` and
  `acl.authorize_query` honour an active one, so every existing write and
  raw-SPARQL path picks it up with no call-site changes. Never confers
  replace, admin or a Role; only ever covers the delegator's own
  persona-user graphs; bounded lifetime (default 7 days, max 90); a
  deactivated delegator's delegations stop working immediately.
  [PR #27](https://github.com/kurtcagle/holon-bridge-python/pull/27)
- **`GET /holon` and the `get_holon` MCP tool gain `on_behalf_of`.** Reads
  the delegator's scope, limited to exactly the graphs the delegation names
  -- the one deliberate, guarded exception to "a caller can only ever get
  their own scope". Refused with a 403 when no active read delegation
  exists, never silently falling back to the caller's own scope.
  [PR #27](https://github.com/kurtcagle/holon-bridge-python/pull/27)
- **Request-supplied IRIs are now validated before they reach generated
  Turtle or SPARQL** in the delegation code (`delegation.safe_iri`), with
  control characters escaped in literals. Written with regression tests
  that fail if the defence is removed.
  [PR #27](https://github.com/kurtcagle/holon-bridge-python/pull/27)

### 2026-09-27

- **Lucene full-text search provisioning.** New `holonbridge/provisioning.py`,
  `POST /datasets/{name}/text-index`, and the `provision_text_index` MCP
  tool -- adds a `jena-text` Lucene index to an existing dataset's Fuseki
  assembler file, with a sane default field set (`rdfs:label`/`comment`,
  `skos:prefLabel`/`altLabel`/`definition`/`comment`, `dcterms:title`,
  `sh:name`/`description`) and per-dataset `extra_predicates`. Admin-gated,
  preview-before-commit by default. [PR #24](https://github.com/kurtcagle/holon-bridge-python/pull/24)
- **Scheduler no longer takes the whole bridge down on a Fuseki hiccup at
  startup.** `Scheduler.start()` now degrades to an empty task list plus a
  loud warning if `reload()` fails, instead of letting the exception abort
  the entire FastAPI lifespan. Closes HB_SCHEDULER_STARTUP_HARD_DEPENDENCY,
  hit for real in production the same day this was found.
  [PR #25](https://github.com/kurtcagle/holon-bridge-python/pull/25)
- **Fixed invalid Turtle in the text-index provisioning tool.** The
  `text:map ( ... )` collection items were being joined with commas, which
  is invalid inside a Turtle collection (valid only in a predicate-object
  list). Because Fuseki's directory-config loader aborts the *entire*
  server on one bad assembler file, this took every dataset on the
  instance down, not just the one being provisioned. Fixed the join
  separator and added a parse-before-write safety check so a syntax error
  is now a raised error, never a written file discovered broken at the
  next restart. [PR #26](https://github.com/kurtcagle/holon-bridge-python/pull/26)
- Verified the whole Lucene path end to end: offline backfill of
  pre-existing data (`jena.textindexer`) against `chloe`, live auto-indexing
  of new writes against a fresh `test2` dataset, and the per-dataset
  identity-bootstrap requirement (`holonbridge/bootstrap.py`,
  `holonbridge-bootstrap-admin`) that a brand-new dataset needs before any
  `AnimusDep`-gated write will succeed in it. See
  `docs/provisioning-new-dataset-for-search.databook.md` for the full
  runbook.

<!-- databook:id: release-log -->
```turtle
@prefix hb:      <https://w3id.org/holonbridge/> .
@prefix rdfs:    <http://www.w3.org/2000/01/rdf-schema#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix xsd:     <http://www.w3.org/2001/XMLSchema#> .

hb:release-2026-12-31-n a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "DataBook library 2.1.0" ;
    dcterms:description "constraints.txt has databook==2.1.0 in place of 2.0.1, and pyproject.toml takes databook>=2.1,<3, since packet.py uses databook.header.fields_of and HeaderFields.describe. Reading and writing DataBooks do not change." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/147> .

hb:release-2026-12-31-m a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "The header graph of a packet has the standard header fields" ;
    dcterms:description "packet.standard_fields adds the triples that the core header shapes, the shapes of declared profiles and the DataBook's own shapes give, beside the JSON-LD lift, in the same per-packet graph. A field that the lift has under the same predicate is left to the lift. Without an id that is an absolute IRI, the standard fields are left out with W_HEADER_NO_ID. The warnings are in the answer of /ingest." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/147> .

hb:release-2026-12-31-l a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "RDF blocks that /ingest leaves out are named" ;
    dcterms:description "DataBook.left_out(block) gives W_BLOCKS_NOT_LANDED with the id and language of each other turtle, turtle12, json-ld, trig or shacl block that has content and is not a sample. /ingest adds it to the warnings in its answer, for an inline DataBook and a fetched one. create_holon and create_message are unchanged." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/146> .

hb:release-2026-12-31-k a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "/ingest answers with the result of the shapes check" ;
    dcterms:description "The answer has validated and validation from write_turtle_to_graph, so the sender sees sh:Warning and sh:Info results. The detail of the ingest stage says in a few words whether the payload was checked, and is kept with the hb:Message." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/146> .

hb:release-2026-12-31-j a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "The ingest stage counts the triples it wrote" ;
    dcterms:description "triplesWritten of the ingest stage, in the answer and in the hb:Message, is the number of distinct triples in the payload, counted with pyoxigraph so that RDF 1.2 is read. It was always 0." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/146> .

hb:release-2026-12-31-i a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "A value with an apostrophe works where a placeholder is written inside quotes" ;
    dcterms:description "substitute_params renders a complete term, which fits only where the query puts the placeholder on its own. Inside a single-quoted string the term is now escaped for that string; inside a double-quoted one a term with quotes is refused with a 400. Placeholders outside quotes are rendered as before." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/145> .

hb:release-2026-12-31-h a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "A stored update whose graph comes from a parameter needs the caller's own write access" ;
    dcterms:description "An update whose definition names its graphs keeps definer's rights: it was checked against whoever registered it, and reaching it is enough. Where a parameter supplies or changes the graphs, run asks authorize_update of the caller, as /sparql/update does." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/145> .

hb:release-2026-12-31-g a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "Running a stored query needs read access to what it reads" ;
    dcterms:description "/named-query/{id}/run, /named-projection/{id}/run and projection hooks over a named query put the bound text through the read check of an ad-hoc query, with its target graph and holon scope. A refusal is a 403 before anything is read. A pending delivery whose graph a parameter picked can be collected only by an administrator, because the record does not say which graph it holds. Administrators bypass the check." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/145> .

hb:release-2026-12-31-f a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "A pipeline checks its rule stages against whoever starts it" ;
    dcterms:description "run_pipeline with a requested_by person checks every stage that names a rule before the first stage runs, and refuses the whole run if one fails. /ingest with a pipeline resolves it through persona reachability, as /pipeline-run does. Runs by the scheduler have no person and are not checked; only administrators set up tasks." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/144> .

hb:release-2026-12-31-e a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "Running a named rule needs the access to do what it does" ;
    dcterms:description "/named-rule/{id}/run and /named-rules/run ask for check_write on the graph the run writes, a target_graph override included, check_replace as well for Replace, Sync and Supersede, and the read check of an ad-hoc query on the bound CONSTRUCT. A refusal is a 403 before anything is read or written. Administrators bypass the grants." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/144> .

hb:release-2026-12-31-d a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "Supersede rules no longer fail on every run" ;
    dcterms:description "The two SELECTs in _apply_supersede that look for the live value used hb:supersededBy with no PREFIX, so Jena answered 400 and the run stopped at its first subject and predicate, with nothing written. Both declare it now." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/143> .

hb:release-2026-12-31-c a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "What a rule's check looks at follows its write mode" ;
    dcterms:description "Replace and Sync: the CONSTRUCT result, in full. Append and Supersede: the target with the result added, refusing only on violations the target does not already have; under Supersede the replaced values are left out. The check and the write share one hold of the dataset write lock. A trigger's proposal keeps the rule's shapes (hev:proposedValidateWith), and approval applies them unless the reviewer names a shapes graph." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/143> .

hb:release-2026-12-31-b a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "Named rules can be checked before they write" ;
    dcterms:description "hb:validateWith on a hb:NamedRule names one or more shapes graphs. A violation refuses the run with a 422 and writes nothing; an empty or unusable shapes graph refuses it with a 400. Results are left out for a caller who cannot read the graphs they quote. Rules without the property are unchanged." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/143> .

hb:release-2026-12-31-a a hb:ReleaseNote ;
    dcterms:date "2026-12-31"^^xsd:date ;
    rdfs:label "DataBook library 2.0.1" ;
    dcterms:description "constraints.txt has databook==2.0.1 in place of 2.0.0; pyproject.toml still takes any version 2. Of the library modules the bridge imports, only rdf.py differs: to_rdf takes an optional graph_for, which the bridge does not pass, so reading, writing and the graph names of /databook/to-rdf do not change." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/142> .

hb:release-2026-12-30-a a hb:ReleaseNote ;
    dcterms:date "2026-12-30"^^xsd:date ;
    rdfs:label "The DataBook reader comes from PyPI" ;
    dcterms:description "pyproject.toml requires databook>=2.0,<3 in place of a commit of kurtcagle/databook, and constraints.txt has databook==2.0.0. Between the two, only the library's version number differs. The hatch setting for direct references is gone, since nothing uses one." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/141> .

hb:release-2026-12-29-f a hb:ReleaseNote ;
    dcterms:date "2026-12-29"^^xsd:date ;
    rdfs:label "Blocks marked printed, hidden or reference never land" ;
    dcterms:description "holonbridge.databook.DataBook.primary_graph_block passes over a block marked mode=printed, hidden or reference, or display-only, and block(id) refuses one, so create_holon, create_message and /ingest no longer write a sample. A request that leaves nothing to land is a 400 that gives the marking as the reason. An empty block is refused by id too. /databook/to-rdf with parse_payloads leaves a marked block as text." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/140> .

hb:release-2026-12-29-e a hb:ReleaseNote ;
    dcterms:date "2026-12-29"^^xsd:date ;
    rdfs:label "One DataBook reader, shared with the DataBook CLIs" ;
    dcterms:description "holonbridge.databook and holonbridge.databook_rdf are now thin layers over the databook Python library, pinned to a commit in pyproject.toml. Older forms (annotations inside the fence, a header in a script element) are read in full, and create_holon, create_message and /ingest return warnings that name them. A document the library refuses for an unclosed fence or a repeated id still loads for ingestion, with a warning. parse_payloads and from-rdf read RDF 1.2. Payload hashes change once for documents in an older form or with Windows line endings." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/140> .

hb:release-2026-12-29-d a hb:ReleaseNote ;
    dcterms:date "2026-12-29"^^xsd:date ;
    rdfs:label "Graph permissions, read the way Jena reads a query" ;
    dcterms:description "holonbridge.sparql_text tokenises SPARQL 1.2 as Jena's scanner does and reports every graph a query or update names, resolving PREFIX and BASE, and raises Unreadable for text that two readers could split or resolve differently. acl.analyse_graph_refs unions it with the rdflib algebra walk and replaces the keyword search used for RDF 1.2. SERVICE is admin-only like LOAD; DESCRIBE with no FROM, graph or holon is admin-only; the graph field of /sparql/select and /sparql/construct is authorised. check_write and check_replace refuse a target that is not a plain absolute IRI. /validate needs an identity and read or write access to target_graph and shapes_graph; /graph-op copy and add, /ingest source_graph, and the graph field of named-query and named-projection runs need read access. Named-query registration classifies the text with its parameters filled in. Shapes that use SERVICE are refused. authorize_reads refuses a stored text whose graph is its focus. The structural freeze treats Turtle or updates that rdflib cannot read, or reads differently from Jena, as unreadable. Compared with Jena 6.2.0's parser on random texts." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-12-29-c a hb:ReleaseNote ;
    dcterms:date "2026-12-29"^^xsd:date ;
    rdfs:label "Two checks that could be passed by" ;
    dcterms:description "working_store.refuse_egress follows the SPARQL grammar's tokens (comments ending at a carriage return, keywords joined to a prefixed name, less-than signs, escapes in names) and refuses when it cannot tell. evidence.fluent_state_triples reads candidates with pyoxigraph as RDF 1.2, resolves IRIs as Jena does, and raises UnreadableEvidence for text it cannot read; approve_candidate then raises CandidateUnreadable and POST /candidate/{id}/approve answers 422 evidence_unreadable, with nothing merged. Fluent state quoted in a triple term but not stated is let through (evidence.REFUSE_QUOTED_STATE). pyoxigraph moves from the 'working' extra to the dependencies. The evidence check was compared with Jena Fuseki 6.2.0." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-12-29-a a hb:ReleaseNote ;
    dcterms:date "2026-12-29"^^xsd:date ;
    rdfs:label "Faster writes in the working store, and timings" ;
    dcterms:description "holonbridge.working_store keeps the exact size of a store instead of scanning it twice on each update. Updates made only of INSERT DATA, or only of DELETE DATA, are measured by looking up the triples they name; check-out, push and discard count only the graph they change; any other update, a failure part-way and a reopened store lead to one full count. The meaning of 'triples' in the answer and the way WORKING_STORE_MAX_TOTAL is applied are unchanged. Each call logs op, result, pool_ms, lock_ms, work_ms, triples and rows at INFO, with no SPARQL, graph names, triples or owners." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-12-29-b a hb:ReleaseNote ;
    dcterms:date "2026-12-29"^^xsd:date ;
    rdfs:label "Evidence graphs for holons" ;
    dcterms:description "New holon graph role 'evidence' (holon:hasEvidenceGraph, {holon}:g:evidence:{n}) for received material and draft claims that have not been vetted. Opt-in, with no dataset-wide counterpart, so adopting one means naming a graph. HolonGraphs.default_graphs() is the holon's scope less its own and referenced evidence graphs, and is what a scoped query, a named query and a trigger condition read when they name no graph. scope_graphs() still includes evidence, so it can be read by name, is covered by the read gate, and a write to it still wakes the holon's triggers. The catalog shapes enforce a single owner and allow it as a reference role." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/138> .

hb:release-2026-12-28-a a hb:ReleaseNote ;
    dcterms:date "2026-12-28"^^xsd:date ;
    rdfs:label "A persistent working store beside Fuseki" ;
    dcterms:description "holonbridge.working_store gives each administrator an on-disk pyoxigraph store per MCP instance (WORKING_STORE_DIR, HOLONBRIDGE_INSTANCE; off by default; optional extra 'working'). Graphs are checked out from any dataset the caller administers, changed privately, compared with a sealed base, and pushed back as one SPARQL update holding only the added and removed triples. A push re-reads the original under the dataset write lock and is refused if it has moved, and passes check_write, the structural freeze, SHACL on the resulting graph, audit and triggers. Existing blank nodes and event, fluent and scene graphs cannot be changed by a push. SERVICE and LOAD are refused. Seven routes under /working and seven MCP tools. Tested on Jena Fuseki 6.1.0 and 5.5.0." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-12-07-b a hb:ReleaseNote ;
    dcterms:date "2026-12-07"^^xsd:date ;
    rdfs:label "DataBooks as RDF: prose and blocks of any language, in order, with a canonical round trip" ;
    dcterms:description "holonbridge.databook_rdf parses a DataBook into frontmatter plus an ordered list of prose and fenced-block segments (any language, with databook:id, header comments and mode directives), describes it as RDF with the order held as an rdf:List, and renders it back. The round trip is a canonical form rather than byte-exact; sources and prose are preserved exactly. Routes /databook/to-rdf, /from-rdf, /store, /render and /sequence and five MCP tools. /store replaces a graph dedicated to the document and refuses (409) any graph holding other content, because merging a stored document twice would make a second sequence, which from_rdf refuses. Tested on rdflib, including a round trip of the 1,311-line wizard DataBook and a seeded fuzz, not on a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-12-03-g a hb:ReleaseNote ;
    dcterms:date "2026-12-03"^^xsd:date ;
    rdfs:label "Fluent state in evidence is refused, not diverted" ;
    dcterms:description "approve_candidate raises FluentStateInEvidence (a CandidateError) when the candidate's Turtle carries fluent state (holonbridge.evidence.fluent_state_triples: holon:currentValue, holon:currentAssertion, hevt:forFluent, hevt:supersedes, hevt:invalidatedAt, and every triple of a hevt:StateAssertion or of a subject carrying hevt:forFluent), before any write; POST /candidate/{id}/approve answers 422 fluent_state_in_evidence with total and the first 20 triples, and the candidate stays Pending. This replaces the divert behaviour of hb:release-2026-12-03-f: hev:DivertedClaim, hev:divertedFluentTriples and the diverted response field are removed. Settled: trigger exception, mixed packets refused. Open: refusing at staging too. Tested against rdflib, not a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-03-f a hb:ReleaseNote ;
    dcterms:date "2026-12-03"^^xsd:date ;
    rdfs:label "Approving evidence never writes fluent state" ;
    dcterms:description "approve_candidate partitions the candidate's Turtle (holonbridge.evidence.partition): triples with predicate holon:currentValue, holon:currentAssertion, hevt:forFluent, hevt:supersedes or hevt:invalidatedAt, and every triple of a hevt:StateAssertion or of a subject carrying hevt:forFluent, are held back; the rest merges as before. Held-back triples are recorded on the candidate as hev:DivertedClaim nodes (hev:claimSubject, claimPredicate and claimObject as links for plain IRIs, or claimSubjectText, claimPredicateText and claimObjectText as N3 text), plus hev:divertedFluentTriples with the total, in the same update as the decision; at most 200 claims are recorded. The approval response gains divertedFluentTriples and diverted when anything was held back. A candidate that is entirely fluent state makes no write and is still decided; a candidate with none is merged unchanged. Settled design: evidence pathway (candidate until approved), separate command pathway, trigger exception. Not done: envelope header for evidence versus command, a general evidence-submission route, /ingest and push_turtle still write any triple a caller holds a graph grant for, trigger fluent actions are dataset-wide only, derived assertions do not yet cite their evidence. Tested against rdflib, not a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-03-e a hb:ReleaseNote ;
    dcterms:date "2026-12-03"^^xsd:date ;
    rdfs:label "Per-fluent write grants, dataset-wide or for one holon" ;
    dcterms:description "A holon:FluentGrant (grantee, exact fluents via holon:coversFluent or IRI prefixes of at least eight characters via holon:coversFluentPrefix, optional holon:validUntil, revocable with holon:revokedAt) lets a person write named fluents through POST /fluent/update and /fluent/update-many without the three graph grants, when a live grant covers every fluent in the request; it gives no graph write. POST /fluent-grant, POST /fluent-grant/revoke and GET /fluent-grant are admin only and checked against the real caller. A grant carries an optional holon:inHolon (the holon's catalog IRI; POST /fluent-grant takes holon as slug or IRI, 404 unknown_holon): a write through a holon is covered only by a grant for that holon, a dataset-wide write only by a dataset-wide grant, and a record naming more than one holon covers nothing. The audit record names the grant in authorisedBy (the first for a batch) and all of them in authorisedReason. Not done: an MCP tool for grants, token expiry, acting-for delegation." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/110> .

hb:release-2026-12-03-d a hb:ReleaseNote ;
    dcterms:date "2026-12-03"^^xsd:date ;
    rdfs:label "Portals belong to a holon" ;
    dcterms:description "GET /portals, GET /portal/{id}, POST /portal, POST /portal/{id}/status, DELETE /portal/{id}, POST /portal/{id}/traverse and the matching MCP tools take an optional holon. portal.load_holon_portals merges a holon's reactor graphs, those it references and the dataset's portals graph (first definition wins, shadow warnings) and Portal.registry records the source graph; list and get entries gain registry and owned when a holon is named. portal.portal_registry_graphs gives the graphs whose portals govern a write made through a holon, and governing_portals takes them (portal_graphs) beside the fluent's declaration graphs (state_graphs), so POST /fluent/update and /fluent/updates with holon refuse a holon-governed position property (409 portal_governed) and a dataset portal still governs a holon's fluents; a dataset-wide write of the same fluent IRI is unchanged. traverse takes graphs, queries and scope: the position fluent is read from the holon's scene graphs, its current value and the transaction use the holon's FluentGraphs (409 no_graph_for_role when it has no fluent graph), the lock and effect resolve through the holon's merged named-query registry and run over its scope (Fuseki only, 400 holon_scope_unsupported otherwise), and the caller needs the write grants of POST /fluent/update with holon plus read access across the scope. Register writes into the holon's first own reactor graph under {holon}:portal:{id}, replacing an id the holon already has (even one authored under another IRI) and shadowing an inherited one, 409 no_registry_graph when it owns none, 400 graph_outside_holon for boundary_shapes outside the scope; status and delete act only on an own graph (409 not_own_registry). Without a holon every route behaves as before. Known limits: pipelines are deferred and stay dataset-wide, lifecycle write_block and resolve_successor and trigger fluent actions still check the dataset's portals, the portal_governed message can name a portal id from a referenced graph the caller may not read, and nothing was run against a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-03-c a hb:ReleaseNote ;
    dcterms:date "2026-12-03"^^xsd:date ;
    rdfs:label "Triggers belong to a holon, and sweeps visit holons" ;
    dcterms:description "GET /named-triggers, GET /named-trigger/{id}, POST /named-trigger/{id}/evaluate, POST /named-trigger, POST /named-trigger/{id}/status, DELETE /named-trigger/{id}, POST /named-triggers/reload and the matching MCP tools take an optional holon. triggers.load_holon_named_triggers merges a holon's reactor graphs, those it references and the dataset's named-triggers (first definition wins, shadow warnings), and Trigger.registry records the source graph. evaluate_triggers(holon=...) loads only triggers in graphs the holon owns, so an inherited trigger fires for its owner and the ledger keyed by trigger node and focus stays unambiguous; the condition and rule resolve through the holon's merged named-query and rule registries and run against its scope (client.select and construct dataset parameters, execute_named_rule scope; Fuseki only); a rule must write into an active graph the holon owns, otherwise the firing fails (target_outside_holon) before the condition runs; agent and fluent actions are refused in a holon (holon_action_unsupported); the definer's re-check also requires read access to every graph in the scope. Register writes into the holon's first own reactor graph under {holon}:trigger:{id}, replacing an id the holon already has (even one authored under another IRI), 409 no_registry_graph when it owns none; status and delete act only on an own graph (409 not_own_registry); register, status and evaluate refuse a rule aimed outside the holon (400 target_outside_holon) and non-rule actions (400 holon_action_unsupported). triggers.holons_with_reactors and evaluate_all run the dataset's triggers as before and then each holon that owns a reactor graph; trigger_hook.after_write narrows holons to those whose scope reaches a written graph (all when unknown), fluent.py and the scheduler's trigger-sweep visit every holon with triggers, one holon's failure is logged and does not stop the others, and what a write touched is worked out once. A dataset with no catalog evaluates exactly as before. Known limits: agent and fluent actions, candidate approval targets and the ledger stay dataset-level, a holon whose triggers read the dataset's graphs through a reference to them cannot see unreferenced graphs, portals and pipelines are still dataset-wide, and nothing was run against a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-03-b a hb:ReleaseNote ;
    dcterms:date "2026-12-03"^^xsd:date ;
    rdfs:label "Named rules can be found and run per holon" ;
    dcterms:description "GET /named-rules, GET /named-rule/{id}, POST /named-rule/{id}/run, POST /named-rules/run, POST /named-rules/reload and the matching MCP tools take an optional holon. holon_registry.registry_view(role='reactor', dataset_graph=named-rules) gives the sources (own reactor graphs, referenced reactor graphs, the dataset rule graph); named_rules.load_holon_named_rules merges them with first-definition-wins, shadow warnings and the declared order, and NamedRule.registry records the source graph. A holon run reads through the holon's scope (execute_named_rule takes scope, the dataset parameters for its CONSTRUCT; Fuseki only) and writes only into an active graph the holon owns: 400 target_outside_holon, also for a dry run and a target_graph override; run-all reports such rules in errors and runs the rest. The read gate runs on every request over every source graph. The shared route checks moved to routes/holon_scope.py (holon_view, scope_dataset), now used by named queries as well. Without a holon every route behaves as before. Known limits: rules have no register or delete route so there is no per-holon write side; triggers (which name rules and condition queries by id) and sweeps, portals and pipelines are still dataset-wide; an unscoped run is unchanged. Tested on rdflib with a scoped-dataset stand-in, not a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-03-a a hb:ReleaseNote ;
    dcterms:date "2026-12-03"^^xsd:date ;
    rdfs:label "Named queries can be registered, found and run per holon" ;
    dcterms:description "GET /named-queries, GET /named-query/{id}, /schema, POST /named-query/{id}/run, POST /named-queries/reload, POST /named-query, DELETE /named-query/{id} and the matching MCP tools take an optional holon. holon_registry.registry_view gives a holon's registry sources for a role: its own active graphs, then graphs it references for that role, then the dataset graph; named_queries.load_holon_named_queries merges them, the first definition of an id winning and each shadowed one reported as a warning, and NamedQuery.registry records the source graph. The cache keys a holon view by holon and a digest of its sources, and RegistryCache.invalidate(kind) now also drops that kind's per-holon family. acl.holon_read_gate runs over every source graph on every request. A holon run scopes reads with the Phase 5 dataset parameters (400 graph_outside_holon for a graph outside the scope, 400 holon_scope_unsupported off Fuseki, 403 for a restricted graph in the scope); an update is not scoped. Register writes into the holon's first own named-query graph under {holon}:query:{id}, overwriting in the graph where the holon already has the id (409 no_registry_graph when it owns none); delete removes only from an owned graph (409 not_own_registry otherwise) and keeps the dataset registry's permission-before-existence order. Without a holon every route behaves as before. Known limits: rules, triggers, portals and pipelines stay dataset-wide, registration into a holon needs the catalog to have declared a named-query graph (administrators), an unscoped run is not read-gated. Tested on rdflib with a scoped-dataset stand-in, not a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-02-h a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "An existing dataset can be adopted as a catalogued holon" ;
    dcterms:description "POST /catalog/adopt and MCP adopt_catalog_holon (administrators only) call holon_catalog.adopt_entry, which writes one catalog entry over graphs that already exist in a single INSERT DATA (entry_insert now takes explicit graph IRIs). With no graphs the holon owns the dataset's scene, events (for event and fluent), shacl, named-queries and named-triggers graphs, the implicit root made explicit under a minted urn:holon:{slug}-{uuid}; roles narrows this (scene required), graphs replaces or adds a role's graphs, restricted adopts with holon:readAccess holon:Restricted. Refused: a graph another holon owns (409 graph_owned), a bridge system graph (400 system_graph: holons, catalog, ontology, taxonomy, registries and the audit graphs), an unusable IRI, more than 50 graphs, a taken slug. Adopt then extract is the migration path from a dataset-wide layout. Known limits: a fluent declared only in the dataset holons graph is not writable through the adopted holon until its declaration is copied into an adopted scene graph (pinned by a test; legacy writes unchanged), existing subjects are not made parts of the adopted holon, no un-adopt. Tested on rdflib with a non-union default graph, not a live Jena." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-02-g a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "A subordinate holon can be extracted from a catalogued one" ;
    dcterms:description "POST /catalog/holon/{id}/extract and MCP extract_catalog_holon (administrators only) call holon_extract.extract, which under the write lock builds one SPARQL Update: hc.entry_insert (the pure half of create_entry) writes the new catalog entry, a DELETE/INSERT moves every triple whose subject is in the set from the parent's own scene graphs to the new holon's first scene graph, a second moves hevt:forFluent ledger entries of moved fluents from the parent's own fluent graphs to the new holon's first fluent graph, and INSERT DATA adds C holon:isPartOf P to a scene graph of each and s holon:isPartOf C for each subject. Subjects keep their IRIs; the new holon inherits holon:readAccess and, unless inherit_references is false, the parent's references. Refused before writing: unknown parent (404), taken slug, no or too many subjects (limit 500), unsafe IRI, a catalogued holon as subject, a subject not described in the parent's own scene graphs (404), a blank-node object (409), ledger entries with no fluent role on the new holon (409). Known limits: event, shape, named-query, reactor graphs and hevt:Transaction records stay with the parent, fluent triggers do not fire, lifecycle is not consulted, no portal is left behind, no undo, and Jena applying a multi-operation update as one transaction is assumed, not verified live. Tested on rdflib with a non-union default graph." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-02-f a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "Queries, reads and exports can be scoped to one catalogued holon" ;
    dcterms:description "POST /sparql/select, /sparql/construct and the matching MCP tools take holon: HolonGraphs.scope_graphs (own active graphs in every role, then references) is sent as SPARQL Protocol dataset parameters, default-graph-uri and named-graph-uri once per graph via fuseki.dataset_params, so a query naming no graph reads their merge, GRAPH over any other graph matches nothing and the protocol dataset replaces FROM and FROM NAMED. A graph given with holon must be in scope; an unknown holon is a 404; a store that cannot take the parameters is refused (400 holon_scope_unsupported). A catalog entry may carry holon:readAccess holon:Restricted (POST /catalog/holon/{id}/read-access, restricted on create, MCP set_holon_read_access); acl.holon_read_gate then refuses reads of that holon's graphs unless the caller is an administrator, is named by the holon's holon:grantsRead, or holds a read delegation naming the graph. It runs in authorize_query for named graphs and for a scoped query's scope graphs, and in GET /holon; a reference into a restricted holon does not open it; ownership and the flag are read fresh from the catalog graph. POST /admin/dataset/export and export_dataset take holon: only the graphs the holon owns, with holon metadata in the manifest, retained separately from whole-dataset exports. The default is open, so nothing readable before is gated. Known limits: no import, read named queries are definer's rights and are not gated at registration, restriction covers content not existence and has no per-role setting, Fuseki only, and the protocol behaviour was not run against a live Fuseki (tests/test_holon_scope_live.py is skipped without HOLONBRIDGE_TEST_FUSEKI_URL)." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-02-e a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "A catalogued holon takes fluent writes and is validated against its own shapes" ;
    dcterms:description "fluent.FluentGraphs names the graphs one fluent write touches: ledger (first active own fluent graph), scene (first active own scene graph), state and history (the scene and fluent read scopes), ontology and shapes. update_fluent, update_fluents, prior_value, POST /fluent/update, /fluent/transaction, GET /fluent/{id}/prior and the matching MCP tools take an optional holon; the ACL check covers ledger, scene and sequences. A holon with no active fluent graph is refused (409) and a write is never redirected to a dataset-wide graph; ensure_scene_home refuses a write when the current value sits in another scene graph. shacl.load_shapes merges several shape graphs and fails closed on an unparseable one; ingest.default_shapes_for resolves a holon-owned target to its own and referenced shapes plus the dataset shapes graph. portal.governing_portals reads the fluent declaration from the holon's graphs, since otherwise a portal would not govern a catalogued fluent. Without a holon every query is unchanged, pinned by a golden file. Known limits: writes still take the dataset lock, lifecycle is dataset-wide and cannot be applied to a catalogued holon, a value in a retired scene graph is not detected, merged shapes union same-IRI constraints, no split-fluents route, scheduler shape resolution and structural_freeze not changed. Tested on rdflib and stubs with pyshacl for gated cases, not a live Jena." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-02-d a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "A catalogued holon is read from its own and referenced graphs" ;
    dcterms:description "persona_scope.resolve_scope_graphs takes an optional catalogued holon and replaces only the ground-truth tier with the holon's scene graphs: own graphs share one rank (their union), each referenced graph takes its own lower rank in reference order, and persona tiers stay above. ScopedGraph gains source (own, referenced or None). holon.py as_of_query, _list_mode_fluents and _boundary_shapes take a ReadGraphs built from the catalog and emit VALUES ?g GRAPH ?g blocks via rdfutil.in_graphs, which refuses an unsafe IRI; fluent history is read through the fluent role, predicate discovery reads referenced ontology graphs plus the dataset ontology, and boundary shapes read own and referenced shape graphs plus the dataset shapes graph. get_holon frontmatter gains a catalog block and a graph.graphs list; graph.named_graph and scene_graph stay, set to the holon's first own scene graph. GET /holon resolves the IRI through the catalog (a slug works); GET /graphs annotates owned graphs. A holon with no catalog entry and the implicit root emit byte-identical queries, pinned by a golden file captured before the change. Known limits: inbound neighbours held in other holons' graphs are not listed, references are not transitive, a predicate chain must sit in one ontology graph, lifecycle is dataset-wide and cannot be applied to a catalogued holon, as-of is ground truth only. Tested on rdflib with a non-union default graph, not a live Jena." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python> .

hb:release-2026-12-02-c a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "Reads through Jena's union graph name are no longer cleared for ordinary callers" ;
    dcterms:description "GRAPH <urn:x-arq:UnionGraph> reads every named graph in a Jena dataset. acl.authorize_query saw that name as an IRI belonging to no persona and cleared it as always-readable ground truth, so any identified caller could read other people's private graphs, the audit graph and every holon's graphs. Any urn:x-arq: graph reference (matched by prefix, case-insensitively) is now a dynamic reference like GRAPH ?g: administrators may still read through it, everyone else is refused, and updates through it are refused to everyone, admins included. Covers GRAPH, FROM, FROM NAMED, WITH, INSERT/DELETE/DROP/CLEAR, the RDF 1.2 textual fallback, and GET /graph, which uses the same check. Confirmed on a live Fuseki as an admin (store behaviour) and on the real ACL function with a stub; the live bridge was not attacked as a non-admin. No live dataset has a union default graph, so queries naming no graph were never affected. /graph-op and the Fluree lane were not checked separately, and Fluree may have reserved graph names of its own." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/117> .

hb:release-2026-12-02-b a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "Catalogued holons can be created, managed and written to, with holon-level grants" ;
    dcterms:description "New /catalog routes and MCP tools (create_catalog_holon, list_catalog_holons, get_catalog_holon, add_holon_graph, retire_holon_graph, add_holon_reference, remove_holon_reference). Reads are open to any identified caller; every change goes through check_write on the catalog graph, so it is administrator-only, and is audited as a mutation of that graph. POST /holon and create_holon accept holon and role: role picks the holon's first active graph for that role and takes precedence over the DataBook's graph.named_graph; a named graph must be one the holon owns; an uncatalogued holon is a 404; a write that cannot be placed in the holon (no active graph for the role, retired graph, other holon's graph, role mismatch) is refused and never redirected to a dataset-wide graph. check_write and check_replace accept a holon-level holon:grantsWrite or holon:grantsReplace when a catalogued holon owns the target; ownership is read from the catalog graph on every call, not the cached snapshot. A holon-level grant covers graphs added later; grantsWrite still implies no replace; the catalog graph stays administrator-only whatever grants exist. Not in this change: default shapes graph resolution through the owner and a holon-scoped write lock (both move to Phase 4; writes into a catalogued holon still validate against the dataset shapes graph), and a route to manage holon-level grants. Tested on stubs and rdflib, not a live Jena." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/115> .

hb:release-2026-12-02-a a hb:ReleaseNote ;
    dcterms:date "2026-12-02"^^xsd:date ;
    rdfs:label "A dataset can carry a holon catalog: per-holon graph sets with explicit inheritance" ;
    dcterms:description "New graph role catalog (urn:{dataset}:catalog) declares holon:CatalogEntry resources, each owning any number of graphs per role (shape, scene, event, fluent, named-query, reactor) via holon:hasShapeGraph and its siblings, plus ordered holon:references edges to graphs it does not own. Conn.holon_graph mints urn:holon:{slug}-{uuid}:g:{role}:{n}, with no dataset or bank segment; ordinals are never reused and ownership is never parsed from an IRI. holon_catalog.py loads the catalog through RegistryCache and offers resolve, owner_of, list_holons, create_entry (one SPARQL Update), add_graph, retire_graph, add_reference and remove_reference under the write lock; graphs are declared eagerly and materialised lazily. A dataset with no catalog resolves to an implicit root holon on the dataset-wide graphs, with fluent sharing the events graph. shapes/catalog.ttl is bundled into new datasets and targets holon:CatalogEntry, not holon:Holon. The catalog graph is writable only by administrators; an explicit grantsWrite or grantsReplace does not open it. Nothing else calls the catalog yet; routes, MCP tools, holon-level grants and the read path are later phases. Slug uniqueness and reference cycles are enforced in Python, not SHACL. Tested on stubs and rdflib, not a live Jena." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/114> .

hb:release-2026-11-17-f a hb:ReleaseNote ;
    dcterms:date "2026-11-17"^^xsd:date ;
    rdfs:label "Focus: list_avatars, get_focus and set_focus" ;
    dcterms:description "A focus is an avatar (typed holon:Avatar) plus an optional time; the place is read from the avatar's focus fluents (properties typed holon:FocusProperty, nested by holon:focusWithin), from the scene graph for now and from the ledger, as holon.as_of_query reads it, for a past time. Avatar precedence is explicit, then saved, then the dataset's holon:defaultAvatar; none, or two different defaults, is refused. Saved per person and dataset in FocusStore, written through to a JSON file; setting a focus writes no graph and needs no write grant, and is resolved before it is saved. Inactive avatars allowed, Tombstoned refused, succeeded avatars followed. Tested against rdflib's SPARQL engine, not Jena. Vocabulary is in the holon: namespace and not ratified. get_holon does not follow the focus yet." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-11-17-e a hb:ReleaseNote ;
    dcterms:date "2026-11-17"^^xsd:date ;
    rdfs:label "An ingested DataBook leaves a receipt in a new inbox graph that triggers can dispatch on" ;
    dcterms:description "/ingest of a DataBook (inline, or fetched and detected as one) now writes an hb:Packet node to urn:{dataset}:inbox after the payload lands, then calls the post-write hook. Observed facts (hb:receivedFrom, hb:receivedAt, hb:payloadHash, hb:payloadGraph) are kept apart from the document's claims (hb:declaredId, hb:declaredType, hb:declaresProfile); the header never names a handler, a trigger bound to the claimed profile does. A header with an inline JSON-LD @context is lifted into a per-packet graph (urn:{dataset}:inbox:{id}:header) and never into inbox, so a header cannot forge a receipt; a failed lift is recorded and does not fail the ingest. Same declared id and payload hash twice is recorded as Duplicate and not dispatched. New graph role inbox (not a system graph, or the hook would skip it). Raw Turtle and graph-to-graph ingests are unchanged. Tested against stubs and an rdflib dataset, not Jena." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/103> .

hb:release-2026-11-17-d a hb:ReleaseNote ;
    dcterms:date "2026-11-17"^^xsd:date ;
    rdfs:label "Holon succession: close a holon and open a successor with its final state" ;
    dcterms:description "POST /holon/succeed (succeed_holon) freezes the predecessor (Inactive, or Tombstoned on request), reads its final fluent values, creates the successor from the predecessor's outgoing triples (minus fluents, lifecycle and, when a label is given, labels), gives the successor a fluent of its own for each of the predecessor's, and seeds them through update_fluents with prov:wasDerivedFrom pointing at the original assertions. hb:succeededBy and hb:predecessor link the pair; prepare_transition refuses to reactivate a holon that has a successor (409 has_successor); portal crossings into a succeeded holon resolve to the end of its chain and report redirectedFrom. Refusals before anything changes: same_holon, unknown_holon (404), successor_exists, already_succeeded, too_large (more than 20 values), cannot_carry (a datatype or lexical form that would not round-trip). A failure after the freeze removes the successor and restores the predecessor. Not atomic end to end: list members go one per round because a transaction changes each fluent once, and the ledger entries of a rolled-back attempt remain. One-to-one only; blank-node triples are not copied; incoming links are not moved; avatars and cross-dataset succession do not exist. Vocabulary is in hb: pending HCG ratification. Tested on rdflib; not run against a live Fuseki." .

hb:release-2026-11-17-c a hb:ReleaseNote ;
    dcterms:date "2026-11-17"^^xsd:date ;
    rdfs:label "Triggers can deactivate holons (lifecycle rows in a fluent action)" ;
    dcterms:description "The rows of an onFireFluentQuery action may carry ?holon and ?state (Active, Inactive or Tombstoned, as a name or the hb: IRI) and an optional ?reason instead of ?fluent and ?value. Each such row becomes a SetValueMode operation on the holon's lifecycle fluent inside the firing's single update_fluents transaction, so final fluent values and the deactivation land together or not at all. Fluent rows are checked against holder state before the transaction. A holon already in the state is skipped and reported. The ledger note reads lifecycle: STATE (reason) [trigger ID] and the entry is attributed to the person who armed the trigger. The definer needs write access to the holons graph, and the ontology graph the first time a dataset uses lifecycle, checked at every firing. Portal effect rows do not accept lifecycle rows. Prepared steps (vocabulary declaration and creating the lifecycle fluent node) are idempotent and remain if the transaction fails. Tested on rdflib; not run against a live Fuseki." .

hb:release-2026-11-17-b a hb:ReleaseNote ;
    dcterms:date "2026-11-17"^^xsd:date ;
    rdfs:label "Structural freeze: ingest paths refuse inactive holons" ;
    dcterms:description "structural_freeze.structural_block runs in write_turtle_to_graph (/holon, /graph/push, /ingest, /message/create, trigger rule writes) and in /sparql/update. It returns 409 holon_inactive when the write has an Inactive or Tombstoned holon, or a fluent of one, as a subject; 409 lifecycle_governed for any use of hb:lifecycleStatus or a lifecycle fluent subject; holon_inactive of kind replace when a replace would rewrite a graph holding such subjects or any lifecycle state, unless the payload carries every protected triple over verbatim and adds none; and holon_inactive of kind unreadable for an RDF 1.2 payload while any holon is inactive. Subjects are read with turtle_subjects and update_subjects; only subjects a SPARQL update names outright are checked. Not covered: updates whose subjects come from a WHERE clause, CLEAR/DROP/LOAD/COPY/MOVE/ADD, named-rule writes, /graph-op. Fuseki errors during the check refuse the write. Tested on rdflib; not run against a live Fuseki." .

hb:release-2026-11-17-a a hb:ReleaseNote ;
    dcterms:date "2026-11-17"^^xsd:date ;
    rdfs:label "Holon lifecycle: Active, Inactive and Tombstoned" ;
    dcterms:description "POST /holon/lifecycle and GET /holon/lifecycle (set_holon_lifecycle, get_holon_lifecycle) move a holon between Active, Inactive and Tombstoned, recorded as a SetValueMode fluent on the hb:lifecycleStatus property with a ledger entry, valid time and optional reason. Any state may move to any other and no fluent means Active. A shared write_block guard makes /fluent/update, update-many, trigger fluent actions and portal crossings refuse fluents of an Inactive or Tombstoned holder (409 holon_inactive) and any write to the lifecycle fluent (409 lifecycle_governed); it fails closed. Neighbour traversal hides Tombstoned holons unless include_tombstoned is set, and get_holon reports a lifecycle block (current state, even on as-of reads). The write needs the fluent-update grants plus the holons graph, and the ontology graph the first time. Not built: structural freeze on ingest paths, trigger-driven deactivation, succession. Vocabulary is in hb: pending HCG ratification. Tested on rdflib; not run against a live Fuseki." .

hb:release-2026-11-13-i a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "Fluent triggers apply their rows as one transaction" ;
    dcterms:description "The rows of an onFireFluentQuery firing used to be applied one at a time through update_fluent, with a partial outcome when a later row failed. They now go through update_fluents, so all rows land or none does and the partial outcome no longer exists; a firing that cannot be applied is failed and retried on the next evaluation. Constraints: one shared valid time per firing (rows with differing assertedAt are refused), each fluent in at most one row, at most 20 rows (was 50). Portal-governed fluents are still refused. Tested against the real transaction code on rdflib and against stubs; not run against a live Fuseki." .

hb:release-2026-11-13-h a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "hb:Portal and atomic multi-fluent transactions" ;
    dcterms:description "A registered portal joins two holons: from, to, a position property, an optional lock and effect (named SELECTs bound to the traveller as focus) and optional boundaryShapes. POST /portal/{id}/traverse checks Active status, that the traveller's single position fluent is at from, the lock, and the boundary payload, then moves the traveller and applies the effect rows in one transaction. Registering a portal makes its position property portal-governed: update_fluent, update-many and fluent-trigger rows against it are refused with 409 portal_governed until the portal is deleted. New update_fluents / POST /fluent/update-many applies up to 20 fluent changes under one shared guard so all land or none do, recorded as an hevt:Transaction with hevt:inTransaction on each assertion (and hevt:viaPortal, hevt:traveller for a crossing). The lock is evaluated just before, not inside, the transaction. New graph role portals. Tested on rdflib with pyshacl; not run against live Fuseki." .

hb:release-2026-11-13-g a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "Triggers can act by updating fluents (onFireFluentQuery)" ;
    dcterms:description "A new hev:onFireFluentQuery action names a SELECT returning ?fluent and ?value rows (optional ?operation, ?isIri, ?assertedAt, ?description), bound to the focus if it declares a focus parameter, applied through update_fluent as the trigger's definer. Needs reviewRequired=false (enforced at registration, activation and load), read on the condition and action query, and write on the events, scene and sequences graphs, re-checked at firing. Exactly one of onFire, onFireAgent and onFireFluentQuery. Rows are validated first, capped at 50, then applied sequentially and not atomically: a first-row failure is a failed firing and is retried, a later failure is recorded as partial and not retried. No cascade within an evaluation; fireMode EveryEvaluation is refused for these triggers. Tested against stubs with update_fluent replaced by a recorder; not run against a live Fuseki. Superseded in part by hb:release-2026-11-13-i: rows are now applied as one all-or-none transaction, capped at 20, with no partial outcome." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/issues/86> .

hb:release-2026-11-13-f a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "Fluent gate: opt-in holder scope (FLUENT_GATE_SCOPE=holder)" ;
    dcterms:description "update_fluent's pre-commit SHACL check validated only the fluent's live StateAssertion, so a shape needing the holder or a sibling fluent could not gate a write. FLUENT_GATE_SCOPE (assertion by default, unchanged) accepts holder, which adds to the scratch validation graph the triples of a node linking to the fluent, the holons triples of the fluent and its sibling fluents, the current scene values of both from the scratch scene so they reflect this transition, and the holons triples of the new value when it is an IRI. A violation in that neighbourhood blocks updates to its fluents until fixed (not delta-based), and an update can be refused because of another fluent's value. update_fluent takes gate_scope; the route passes the setting. Shapes naming GRAPH are still refused. Verified on Jena Fuseki 5.5.0 and on rdflib with pyshacl." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/issues/88> .

hb:release-2026-11-13-e a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "Triggers: hev:fireMode EveryEvaluation fires on every evaluation, not just the rising edge" ;
    dcterms:description "A state trigger is edge-triggered: a focus fires once and re-arms only when its condition goes false, so an always-true condition fired once over 40 writes and could not refresh a projection. hev:fireMode (Edge by default) now accepts EveryEvaluation, which skips the already-fired check; the trigger's earlier firings are stamped clearedAt at the start of each evaluation so the ledger keeps one live firing per focus. A reviewRequired trigger still stages no second candidate while one is Pending for that focus. Rule actions only; an onFireAgent trigger in this mode is refused at registration. fire_mode added to POST /named-trigger and register_named_trigger. Tested against the in-memory ledger stub, not Jena." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/issues/87> .

hb:release-2026-11-13-d a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "approve_candidate validates the merge when SHACL_REQUIRED is on or a shapes_graph is given" ;
    dcterms:description "approve_candidate passed shacl_required=False and no shapes_graph from the route, so a candidate was always merged unvalidated and the REST and MCP routes could not ask otherwise. The route now passes SHACL_REQUIRED and SHACL_DELTA, DecisionBody and the MCP approve_candidate tool gain shapes_graph (an empty string opts that approval out), and a violation is a 422 that leaves the candidate Pending. Default behaviour with SHACL_REQUIRED off is unchanged. Optional hb:validateWith on named rules is not built. Tests stub the SHACL engine; three of the six new route tests fail on the previous code." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/issues/89> .

hb:release-2026-11-13-c a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "Docs: projection-to-reviewed-answer route and domain-ontology vocabulary map" ;
    dcterms:description "Two new pages under docs/. projection-to-reviewed-answer joins a named projection (builds the prompt), an agent call (recorded, sent only on approval, at most once), a candidate (agent Turtle staged Pending, never written to the target graph) and a claim-check query (compares each cited ledger assertion and value with the ledger), and states that the bridge does not run a model and that approving a candidate runs no SHACL check on this version. domain-ontology-and-bridge-vocabulary tabulates which domain ideas are built in, convention only or the modeller's job, including hevt:insertedAt since PR 85, the one-assertion SHACL gate scope, and that no bridge term links an event to the assertions it brought. No code changed." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/issues/91> , <https://github.com/kurtcagle/holon-bridge-python/issues/92> .

hb:release-2026-11-13-b a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "Live Fuseki tests for transaction-time as-of reads" ;
    dcterms:description "Six cases added to tests/test_get_holon_asof_live.py cover the nested later-assertion clause of as_of_query that PR 85 could not test on rdflib: a superseding entry not yet recorded at inserted_at is ignored, one already recorded wins, no inserted_at leaves valid-time reads unchanged, and an entry recorded after the asked moment is not shown, each with and without a legacy first entry that has no insertedAt. All pass on Jena Fuseki 5.5.0. Test-only change." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-11-13-a a hb:ReleaseNote ;
    dcterms:date "2026-11-13"^^xsd:date ;
    rdfs:label "Fluent ledger: backdatable valid time and recorded insertion time" ;
    dcterms:description "update_fluent already accepted asserted_datetime in Python; the REST request model and the MCP tool now carry it too (naive timestamps read as UTC). Every StateAssertion is stamped hevt:insertedAt with the wall clock, never caller-supplied, so a fact learnt late has a valid time and a transaction time. get_holon's inserted_at now keeps only entries inserted by then and is exposed on MCP; with no inserted_at there is no transaction-time bound, where it previously defaulted to observed_at. Entries from before the change have no insertedAt and count as known. Tested against rdflib, not Jena; the nested FILTER in the as-of query's later-assertion clause is untested for the reason given in test_get_holon_asof.py." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .

hb:release-2026-11-09-a a hb:ReleaseNote ;
    dcterms:date "2026-11-09"^^xsd:date ;
    rdfs:label "Refuse a mode=replace that would leave under 10% of a graph; force_shrink overrides" ;
    dcterms:description "On 6 Oct 2026 a push_turtle mode=replace with a partial payload emptied a 167-triple graph to 1 triple and reported conforms: true. /graph/push, /holon and the MCP push_turtle and create_holon tools now count the graph and the payload (in a throwaway Jena graph) before a replace, and refuse with a 409 when a graph of 20 or more triples would be left with under 10% of its triples, unless force_shrink is true. Pipelines and triggers are not guarded. Replace responses carry triplesBefore and triplesAfter. Fuseki store only; the Fluree store kind needs its own count." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/84> .

hb:release-2026-11-07-c a hb:ReleaseNote ;
    dcterms:date "2026-11-07"^^xsd:date ;
    rdfs:label "env_audit.py: audit a .env by name, not value, and find orphaned variables" ;
    dcterms:description "scripts/env_audit.py --env FILE reads only the variable names in a .env (nothing after the = is stored or reported, not even whether it is empty) and writes a markdown or JSON report: current variables with descriptions and where the code reads them, variables used only by shell or PowerShell scripts, orphan candidates, variables the code reads that the file lacks, and variables .env.example documents that nothing reads. Reads are found with the AST, including helper functions such as _flag. Descriptions come from .env.example, then the comment beside the code. Each name is tagged generated, external, setting or unknown, a heuristic from its name and how the code parses it, with the reason recorded. Orphan means no reference in this repository; Fuseki, ngrok or launcher use needs a manual check, and agent credentials referenced as env:NAME from the graph are handled as the HB_AGENT_ family. A sentinel-secrets test covers every output; another fails when .env.example documents an unreferenced variable." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/82> .

hb:release-2026-11-07-b a hb:ReleaseNote ;
    dcterms:date "2026-11-07"^^xsd:date ;
    rdfs:label "JSON-LD input and output; remote contexts and named graphs refused" ;
    dcterms:description "POST /graph/push accepts format json-ld (payload in data or turtle) and converts it to Turtle in-process with rdflib; /sparql/construct and GET /graph return JSON-LD with format=json-ld (compact by default, expanded on request) and an X-JSONLD-Engine header. JSONLD_OUTPUT_ENGINE=jena asks Fuseki for application/ld+json and falls back to rdflib on 400, 406, 415, 501 or invalid JSON; other Fuseki errors are returned. Input refuses a remote @context (JSONLD_FETCH_CONTEXTS=true fetches through the FETCH_ALLOWLIST egress policy and inlines, up to 3 levels and 10 contexts), @import, named graphs, and documents that convert to no triples; the DataBook json-ld block path shares the converter, which fixes a context fetch made from the bridge before the write was authorised and a silent named-graph drop. JSONLD_MAX_BYTES (5 MB) caps documents both ways. RDF 1.2 triple terms are refused as JSON-LD. Keys a context does not map are still dropped silently, as JSON-LD defines. The jena engine is not tested against a live Fuseki." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/81> .

hb:release-2026-11-07-a a hb:ReleaseNote ;
    dcterms:date "2026-11-07"^^xsd:date ;
    rdfs:label "Dataset export as one zipped TriG file, with expiring download links and an age limit on retention" ;
    dcterms:description "POST /admin/dataset/export (MCP export_dataset) writes the active dataset as SNAPSHOT_DIR/{dataset}/exports/{id}.trig.zip: a TriG file with every named graph as a GRAPH block plus the default graph when it has triples, and a manifest with a sha256. Graphs are fetched as N-Triples and wrapped as text, never parsed (RDF 1.2 passes through); blank-node labels are prefixed per graph so two graphs reusing a label do not merge. Streamed to a temporary file and moved into place; EXPORT_MAX_BYTES is checked while writing. Admin on the dataset; an empty dataset is never exported. GET /admin/dataset/exports and POST /admin/dataset/export/{id}/link list exports and make fresh links. With EXPORT_SIGNING_KEY set, links are HMAC-signed over dataset, export id and expiry, expire (EXPORT_LINK_TTL), need no bearer token, and every bad link is the same 403 that is not audited; exports, links and valid downloads are always audited. SNAPSHOT_MAX_AGE_DAYS removes snapshots and exports older than the limit after a new one is written, never the newest. Restore from an export, scheduling and an automatic off-host push are not built." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/80> .

hb:release-2026-11-05-a a hb:ReleaseNote ;
    dcterms:date "2026-11-05"^^xsd:date ;
    rdfs:label "Candidates keep who approved or rejected them, when and why" ;
    dcterms:description "approve_candidate and reject_candidate replace the candidate's status in one update guarded on it still being Pending and add approvedBy or rejectedBy, decidedAt, an optional decisionReason, decidedByReal for an admin acting as someone else, and a decisionId; the result is read back, so a second reviewer gets a 409 instead of overwriting the first. The approve and reject routes and MCP tools take an optional reason." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/79> .

hb:release-2026-11-01-g a hb:ReleaseNote ;
    dcterms:date "2026-11-01"^^xsd:date ;
    rdfs:label "Ingest source_url passes the outbound egress policy; size cap" ;
    dcterms:description "fetch_source (used by /ingest source_url) now checks the URL and each of up to three redirect hops against the egress policy (https only, public addresses only, no credentials in the URL; or the operator's FETCH_ALLOWLIST, which restricts the fetch to listed hosts and exempts them from the https/public rules). The body is streamed and refused past FETCH_MAX_BYTES (default 10 MiB, counted after decompression). Error text names the failure kind, not the client library's detail, and strips userinfo. Breaking for plain-http, private-address and credentialed URLs. DNS rebinding remains an open limit." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/78> .

hb:release-2026-11-01-f a hb:ReleaseNote ;
    dcterms:date "2026-11-01"^^xsd:date ;
    rdfs:label "Agent calls under the scheduler's capability and ODRL gates, and in the audit graph" ;
    dcterms:description "The agent-dispatch job requires the AgentCall action class on its persona regardless of the declared class, and the daily ODRL count now bounds calls sent (sched:units; a firing sends at most what the tightest limit leaves, manual runs do not draw on it). Placement, approval, rejection, send, result, dispatch refusal and trigger refusal are audit entries carrying the call, endpoint, actor, authoriser and body digest; a call whose send entry cannot be written is not sent. New AGENT_MAX_OPEN_CALLS caps open calls per endpoint (429 / failed firing)." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/77> .

hb:release-2026-11-01-e a hb:ReleaseNote ;
    dcterms:date "2026-11-01"^^xsd:date ;
    rdfs:label "Agent endpoint registry and gated agent calls (triggers, pipelines, scheduler dispatch)" ;
    dcterms:description "hb:AgentEndpoint registry and hb:AgentCall ledger with a human gate on what leaves (the exact request body is stored and sent only on approval, at most once, retry under the same idempotency key) and on what lands (a reply's Turtle is staged as a candidate, never written). Credentials are env: references limited to AGENT_CREDENTIAL_PREFIX and to hosts in AGENT_ALLOWLIST; the endpoint passes the egress policy at registration and at every send. Triggers may fire an agent (onFireAgent) as their definer, held for approval unless both reviewRequired and the endpoint's callReview are false, in which case the agent-dispatch maintenance job sends them; a pipeline agent stage places a call as whoever ran it. Scheduler capability/ODRL gating and the audit graph for agent calls are not yet covered." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/76> .

hb:release-2026-11-01-d a hb:ReleaseNote ;
    dcterms:date "2026-11-01"^^xsd:date ;
    rdfs:label "Post-write trigger hook on all data write paths; definer re-check at firing" ;
    dcterms:description "State triggers are evaluated after push_turtle, /ingest, create_holon, approve_candidate, SPARQL update, DELETE /graph, graph-op, named rule and named update runs, and scheduler writes, not only after fluent transitions; bookkeeping-only writes are skipped and a firing does not re-enter the evaluator. watchedPredicate narrowing uses conservatively derived touched predicates (unknown means no narrowing). The person who registered or activated a trigger (hev:armedBy) has their access re-checked when it fires; a lapsed definer's focus is skipped without a ledger entry. New TRIGGERS_REQUIRE_DEFINER setting." .

hb:release-2026-11-01-c a hb:ReleaseNote ;
    dcterms:date "2026-11-01"^^xsd:date ;
    rdfs:label "Named-trigger registration API with registration-time ACL" ;
    dcterms:description "POST /named-trigger, POST /named-trigger/{id}/status and DELETE /named-trigger/{id}, with MCP tools register_named_trigger, set_named_trigger_status and delete_named_trigger. Registration is definer's-rights: the caller needs write on the trigger registry, a reachable SELECT condition and CONSTRUCT rule they may read, and write access to the candidates graph (reviewed) or the rule's target graph, plus replace for wholesale rules (auto-executing). Re-activation re-checks. Manual evaluation now runs only the named trigger and needs the same write access." .

hb:release-2026-11-01-a a hb:ReleaseNote ;
    dcterms:date "2026-11-01"^^xsd:date ;
    rdfs:label "Projection and scheduler routes access-controlled; webhook egress policy" ;
    dcterms:description "Projection routes now require a resolved identity, holon:grantsWrite on the projections graph to operate hooks (grantsReplace to delete) and read access to the hook's scope; scheduler routes are admin-only on the admin dataset. Webhook endpoints must pass an egress policy (https, public addresses, no credentials, no redirects, or WEBHOOK_ALLOWLIST) at registration and at send. Breaking for plain-http and private webhook targets." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/73> .

hb:release-2026-11-01-b a hb:ReleaseNote ;
    dcterms:date "2026-11-01"^^xsd:date ;
    rdfs:label "Trigger re-arming on the falling edge" ;
    dcterms:description "A (trigger, focus) pair that fired can now fire again once its condition has gone false and then true. Cleared firings are stamped hev:clearedAt rather than deleted, a failing condition clears nothing, and a new proposal is not stacked on a Pending candidate for the same focus. Fixes a dangling hev:proposedFromFiring link." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/73> .

hb:release-2026-10-26-a a hb:ReleaseNote ;
    dcterms:date "2026-10-26"^^xsd:date ;
    rdfs:label "MCP own token; claim route 409 audited as a refusal, 404 for unknown dataset" ;
    dcterms:description "The MCP now reads HOLONBRIDGE_MCP_TOKEN, falling back to BEARER_TOKEN (a blank value counts as unset), so it can hold a PROXY_TOKENS token distinct from the legacy one; before, a token under any other name was ignored and every call was a 401 missing bearer token. Startup logs which variable was used, never the value. POST /admin/dataset/initialise now audits a 409 as denied with its code as the reason, and returns 404 unknown_dataset for a dataset the backend does not host (checked after eligibility, skipped if the Fuseki admin API is unavailable). DATASET_CLAIMANTS, the one-token-one-role rule and environment-over-file precedence are documented in .env.example and the README. The 409 audit outcome and the MCP token path were checked live; the 404 against stubs only." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/61> .

hb:release-2026-10-25-b a hb:ReleaseNote ;
    dcterms:date "2026-10-25"^^xsd:date ;
    rdfs:label "Fluent gate applies the graph-crossing SHACL guard" ;
    dcterms:description "The fluent pre-commit check validates through the client directly and so skipped the guard that refuses a SPARQLConstraint referencing GRAPH. On a gated dataset such a constraint silently passed every fluent transition; update_fluent now raises a FluentError naming the shape. Documented the flat form for a per-graph singleton constraint. Constraints that genuinely span graphs remain unenforceable, tracked in #60." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/59> .

hb:release-2026-10-25-a a hb:ReleaseNote ;
    dcterms:date "2026-10-25"^^xsd:date ;
    rdfs:label "Owner role and allowlisted dataset claim" ;
    dcterms:description "Added a reserved owner role above admin (owner implies admin; once an owner exists only an owner may grant, revoke or deactivate admin or owner) and POST /admin/dataset/initialise, which makes an allowlisted, identity-established caller the first owner of a dataset with no owner or admin. New setting DATASET_CLAIMANTS; empty by default, which disables the in-band claim. Legacy shared tokens and open deployments can never claim. A caller with no Person on an unclaimed dataset gets a typed dataset_unclaimed error, shown only if they could act on it. holonbridge-bootstrap-admin now defaults to --role owner and gains --grant-existing." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/58> .

hb:release-2026-10-21-a a hb:ReleaseNote ;
    dcterms:date "2026-10-21"^^xsd:date ;
    rdfs:label "SHACL context: a taxonomy graph role, merged into the validation context beside the ontology" ;
    dcterms:description "New graph role taxonomy (urn:{dataset}:taxonomy) for controlled vocabularies, kept apart from the ontology so they can be granted, versioned and replaced independently. Conn.validation_context_graphs is now (ontology, taxonomy), so shapes in shacl-context that check a value against a concept can see the concept. The taxonomy is read-only context, added to the scratch copy with ADD SILENT and never written to, chosen by the dataset and never by a request. A dataset with no taxonomy graph behaves exactly as before. Every validated write now copies the context graphs into a scratch graph (twice in delta mode), so a very large taxonomy will slow writes; not measured. Tested with the existing fake client, not a live Fuseki run." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/54> .

hb:release-2026-10-07-a a hb:ReleaseNote ;
    dcterms:date "2026-10-07"^^xsd:date ;
    rdfs:label "Identity-bound bearer tokens" ;
    dcterms:description "Added IDENTITY_TOKENS, PROXY_TOKENS and ALLOW_LEGACY_BEARER. A token in IDENTITY_TOKENS is bound to one external identity and require_animus uses it instead of the x-holon-animus-id header (a conflicting header is a 403); only PROXY_TOKENS may assert an identity via the header; the shared BEARER_TOKEN keeps its old behaviour unless ALLOW_LEGACY_BEARER is false. Previously whoever held the shared token could claim any identity, including admin." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/51> .

hb:release-2026-09-27-a a hb:ReleaseNote ;
    dcterms:date "2026-09-27"^^xsd:date ;
    rdfs:label "Lucene full-text search provisioning" ;
    dcterms:description "Added holonbridge/provisioning.py, POST /datasets/{name}/text-index, and the provision_text_index MCP tool for adding a jena-text Lucene index to an existing dataset's assembler file, with sane defaults and per-dataset extra_predicates." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/24> .

hb:release-2026-09-27-b a hb:ReleaseNote ;
    dcterms:date "2026-09-27"^^xsd:date ;
    rdfs:label "Scheduler no longer kills the whole bridge on a Fuseki hiccup at startup" ;
    dcterms:description "Scheduler.start() now degrades to an empty task list with a warning instead of letting a connection error abort the entire FastAPI lifespan on startup. Closes HB_SCHEDULER_STARTUP_HARD_DEPENDENCY." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/25> .

hb:release-2026-09-27-c a hb:ReleaseNote ;
    dcterms:date "2026-09-27"^^xsd:date ;
    rdfs:label "Fixed invalid Turtle in text-index provisioning" ;
    dcterms:description "text:map collection items were being comma-joined, which is invalid Turtle and took down every dataset on the instance when Fuseki's directory-config loader hit it. Fixed the join separator and added a parse-before-write safety check." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/26> .

hb:release-2026-09-27-d a hb:ReleaseNote ;
    dcterms:date "2026-09-27"^^xsd:date ;
    rdfs:label "End-to-end verification of dataset text-search provisioning" ;
    dcterms:description "Confirmed offline backfill (jena.textindexer) against chloe's pre-existing data, live auto-indexing of new writes against a fresh test2 dataset, and documented the per-dataset identity-bootstrap requirement for AnimusDep-gated writes on a brand-new dataset." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/blob/main/docs/provisioning-new-dataset-for-search.databook.md> .

hb:release-2026-09-29-a a hb:ReleaseNote ;
    dcterms:date "2026-09-29"^^xsd:date ;
    rdfs:label "Delegation: revocable, time-boxed read/write access to a Person's own persona graphs" ;
    dcterms:description "Added holon:Delegation (holonbridge/delegation.py, routes/delegation.py, shapes/delegation.ttl) and the create_delegation, revoke_delegation and list_delegations MCP tools. acl.check_write and acl.authorize_query honour an active delegation; check_replace never does. Covers only the delegator's own persona-user graphs, never confers replace, admin or a Role, and a deactivated delegator's delegations stop working immediately." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/27> .

hb:release-2026-09-29-b a hb:ReleaseNote ;
    dcterms:date "2026-09-29"^^xsd:date ;
    rdfs:label "GET /holon and get_holon gain on_behalf_of" ;
    dcterms:description "Reads a delegator's scope restricted to exactly the graphs a read delegation names; the one deliberate, guarded exception to callers only ever getting their own scope. Refused with a 403 when no active read delegation exists." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/27> .

hb:release-2026-09-29-c a hb:ReleaseNote ;
    dcterms:date "2026-09-29"^^xsd:date ;
    rdfs:label "Request-supplied IRIs validated before reaching generated Turtle or SPARQL" ;
    dcterms:description "delegation.safe_iri refuses characters that could change a generated statement's structure, and literals now escape control characters. Regression tests fail if either layer is removed." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/27> .

hb:release-2026-09-30-a a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "Audit log: mutations, refusals and security reads" ;
    dcterms:description "Added holonbridge/audit.py (an ASGI middleware, per-dataset levels off/denials/mutations/standard, hb:AuditEntry vocabulary), routes/audit.py (GET /audit, GET and POST /audit/level) and the list_audit, get_audit_level and set_audit_level MCP tools. Entries record actor, real actor under act_as, target graphs, write mode, authority and refusal reason, with a payload digest and never the payload. The audit graph cannot be written through the API by anyone, admin included, and is readable by admins only. Fails open." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/31> .

hb:release-2026-09-30-b a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "GET /graph refuses the audit graph" ;
    dcterms:description "GET /graph?iri= has no identity check of its own, so it now refuses the audit graph explicitly; that graph is read through the admin-only GET /audit." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/31> .

hb:release-2026-09-30-c a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "Delegation follow-ups: deactivate revokes delegations; writes report authorisedBy" ;
    dcterms:description "deactivate_person revokes every live delegation the Person gave or received in the same atomic update and returns delegations_revoked; write_turtle_to_graph responses now include authorisedBy and authorisedReason." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/30> .

hb:release-2026-09-30-d a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "MCP get_holon and sparql_construct return str | dict" ;
    dcterms:description "A refusal used to fail FastMCP's output validation and surface as an opaque validation error; the tools now return the bridge's error object." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/29> .

hb:release-2026-09-30-e a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "GET /graph requires an identity and applies the /sparql/select read rules" ;
    dcterms:description "GET /graph?iri= previously had no identity check, so anyone with the shared bearer token could read any graph in full. It now depends on AnimusDep and runs acl.authorize_query on a probe for that one graph: a persona graph needs a ReadGrant, an admin bypass or a read delegation, the audit graph is admin-only, and ground truth is readable by any identified caller. Callers sending only the bearer token now get a 401. Supersedes the audit-graph-only refusal from PR 31." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/32> .

hb:release-2026-09-30-f a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "Audit: bridge-owned config, an API floor, time-boxed suspensions, operator levels" ;
    dcterms:description "The audit setting moved from the admin-writable meta graph to urn:{dataset}:audit:config, protected like the audit graph. POST /audit/level accepts only mutations, standard or default; off and denials are either a time-boxed POST /audit/suspend (mandatory reason, at most 240 minutes, self-reverting, start and end recorded) or an operator decision via HOLONBRIDGE_AUDIT_LEVEL / HOLONBRIDGE_AUDIT_LEVELS. Also fixed GET /audit omitting hb:reason. set_audit_level('off') now returns a 400." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/33> .

hb:release-2026-09-30-g a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "Raw SPARQL can no longer reach graphs the ACL never checked" ;
    dcterms:description "acl.analyse_graph_refs classifies every graph position in a query or update (concrete, wholesale, dynamic) and acl.authorize_update applies the rules. Previously GRAPH ?g however bound, FROM/FROM NAMED, WITH, USING and DROP/CLEAR/CREATE/COPY/MOVE/ADD/LOAD all reported no graph and were allowed; a live test wrote to a graph with no grant via INSERT { GRAPH ?g } WHERE { VALUES }. Wholesale operations need grantsReplace, default-graph writes and LOAD are admin-only, dynamic reads are refused to non-admins and dynamic updates to everyone, admins included." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/34> .

hb:release-2026-09-30-h a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "get_holon as-of reads: observed_at on MCP, honest scope, list-fluent guard, UTC-normalised timestamps" ;
    dcterms:description "The MCP get_holon tool gains observed_at. The as-of path now reports the graphs it actually read in scope (neighbourScope carries the neighbourhood scope, asOf.note says the read is ground-truth only), refuses holons with list-mode fluents with a 400 rather than returning the last member as the set, and reads timezone-naive timestamps as UTC (a naive timestamp within 14 hours of an assertion made Fuseki return no fluent value at all). inserted_at is not exposed on MCP because the transaction-time axis is not yet recorded. Verified on Jena Fuseki 5.5.0." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/37> .

hb:release-2026-09-30-i a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "SHACL: a second, ontology-aware shapes graph (context pack)" ;
    dcterms:description "A dataset may keep urn:{dataset}:shacl-context (new graph role shacl-context), validated against the target merged with the dataset's ontology in a scratch copy, because Jena's SHACL service validates one flat graph and a shape that needs the ontology visible is otherwise vacuous or wrong. Writes naming no shapes_graph run both packs and either can return a 422, each result tagged with its pack; context is added after any reduction rule and, in delta mode, to the baseline as well so the ontology's own violations are not blamed on the payload. POST /validate and MCP validate_turtle gain context and merge_context. No context shapes graph means unchanged behaviour. Not fixed here: POST /validate has no identity check." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/40> .

hb:release-2026-09-30-j a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "Fluent updates: a lost race no longer leaves an orphan ledger entry" ;
    dcterms:description "update_fluent ran a compare-and-set scene update beside an unconditional INSERT DATA ledger append in one request, so when two transitions on a fluent read the same current value the loser's scene update correctly no-opped while its ledger entry still landed, leaving two live StateAssertions. The ledger append now carries the same WHERE guard as the scene update, so a loser writes neither half and retries as before, and the pre-commit trial substitutes the scene graph IRI in the ledger statement as well. Tested against a real SPARQL engine (rdflib, not Jena): 5 of 9 new tests fail on the old code. Does not repair existing orphans; the PR has a detection query. Left alone: list-mode operations cannot confirm (8 ledger entries, then an error), and a possible double application under three-way interleaving." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/41> .

hb:release-2026-09-30-k a hb:ReleaseNote ;
    dcterms:date "2026-09-30"^^xsd:date ;
    rdfs:label "Fluent updates: a transition is confirmed by its own ledger entry; mint exhaustion is a 409" ;
    dcterms:description "update_fluent confirmed a transition by comparing the scene graph's current assertion with its own, which failed for list-mode fluents (they never have one, so every ListInsert/ListRemove looped to the attempt limit writing 8 ledger entries, then raised), made a winner retry and re-apply its operation when a third writer landed before its read-back (an Insert delta counted twice), and could report someone else's value as newValue. Since PR 41 a transition's ledger entry exists exactly when it fired, so confirmation now asks the ledger for the transition's own entry. A ListRemove of a non-member is refused up front before an id is minted, and POST /fluent/update now maps SequenceError to a 409 like /sequence/mint instead of a bare 500. Tested against rdflib's SPARQL engine, not Jena: 8 of 9 new tests fail on the previous code." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/42> .

hb:release-2026-10-04-a a hb:ReleaseNote ;
    dcterms:date "2026-10-04"^^xsd:date ;
    rdfs:label "find_delegation: fixed a Jena ARQ crash on the common zero-delegations case" ;
    dcterms:description "find_delegation 500'd against real Fuseki with ARQInternalErrorException: Peek iterator is already empty, on any dataset with no matching Delegation triples for the bound pattern -- the common case, hit via check_write/authorize_query for any identity with no grantsWrite. The rdflib test harness in tests/test_delegation*.py cannot see this; it's a Jena ARQ optimizer bug. Three independent SPARQL-level rewrites (merging two FILTER NOT EXISTS into one via UNION, merging delegatedGraph into the main predicate chain, VALUES instead of a FILTER equality on ?delegator) each fixed their own isolated case live against Fuseki but still crashed combined -- none composed. Fixed by replacing the one correlated query with the simplest possible candidate query (delegate + permission only) plus validity-window, revocation, delegator-status and target/delegator narrowing in Python instead of SPARQL. Verified against the real running service: an unprivileged write now returns a clean 403, not a 500; a real delegation lets the write through with correct attribution. Full test suite unchanged." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pull/43> .

hb:release-2026-12-07-a a hb:ReleaseNote ;
    dcterms:date "2026-12-07"^^xsd:date ;
    rdfs:label "Validation reports can be kept, in a report graph of their own" ;
    dcterms:description "HOLON_ROLES gains report (holon:hasReportGraph; default for new holons) and GRAPH_ROLES gains validation-reports, the dataset-wide report graph used by the implicit root and adopt. POST /validation-report and the record_validation_report MCP tool validate target_graphs as stored (shacl.validate_stored; several graphs and any context graphs merge into a scratch copy that is dropped) and append the report to the holon's report graph (validation_report.resolve_report_graph) as an IRI-minted sh:ValidationReport typed holon:StoredValidationReport with created, validated graph, shapes graph, holon, person and counts. Append-only; latest is a query. GET /validation-report/location and get_report_graph say where reports go. 409 no_report_graph for a holon without one, 400 graph_outside_holon, write checked before validation, reads checked with authorize_query. Not done: /validate and the write gate do not store, no pruning, no context-pack run unless named, Fluree refused." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .
```

hb:release-2026-10-27-a a hb:ReleaseNote ;
    dcterms:date "2026-10-27"^^xsd:date ;
    rdfs:label "Datasets can be created through the bridge (create-only), behind DATASET_CREATORS" ;
    dcterms:description "POST /datasets and the create_dataset MCP tool create an empty persistent (TDB2) or in-memory dataset through Fuseki's /$/datasets admin API, form-based creation, then appending a shacl endpoint to the dataset's Fuseki configuration file (effective after a Fuseki restart) and seeding the bundled shapes (shapes=false to skip). Gated on an established identity listed in the new DATASET_CREATORS setting (empty by default, separate from DATASET_CLAIMANTS); the legacy shared token and an open deployment never qualify. The creator becomes the owner unless claim is false. Strict lower-case names, reserved names refused, case-insensitive existence check, MAX_DATASETS ceiling, successful creations always audited. There is deliberately no drop: a test asserts no DELETE route and no drop method exist. Tested against rdflib and a mocked Fuseki, not a live server." ;
    rdfs:seeAlso <https://github.com/kurtcagle/holon-bridge-python/pulls> .
