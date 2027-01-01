---
title: HolonBridge (Python)
version: 3.0.0
status: test reference implementation, in active development
---

# HolonBridge — Python

A Python implementation of the HGA Server: the bridge between the Holon
Graph Architecture pipeline and an Apache Jena Fuseki backend. FastAPI for
the REST surface, `httpx` for the backend, `rdflib` and `pyoxigraph` where
triples genuinely need to be handled in-process, and an MCP layer on top,
local (stdio) or remote.

The architectural contract is unchanged from the earlier Node bridge, which
this one replaces. External clients never reach Fuseki. The bridge owns
authentication, the SHACL gate, graph-name resolution, and DataBook-level
projection.

```
Claude Code / Desktop (stdio) ─┐
claude.ai (/mcp, /sse) ────────┴─ holonbridge_mcp ─┐
                                                   │   ┌──────────────────────┐        ┌──────────────┐
Browser / artefact ────────────────────────────────┼── │  holonbridge (:3031) │ ────── │ Fuseki :3030 │
PowerShell / CLI ──────────────────────────────────┘   │  FastAPI + httpx     │        │ dataset /ds  │
                                                       └──────────────────────┘        └──────────────┘
```

---

## Status

HolonBridge is a test reference implementation of the Holon Graph
Architecture, not a commercial product. It is open source, under the
[Apache License 2.0](LICENSE).

- **What it suits:** trying the architecture, and running it for yourself or for
  a small team whose members trust each other.
- **What it isn't ready for:** production use with many users. Interfaces and
  access rules still change, so read [What's New](docs/whats-new.databook.md)
  before you update.
- **How it is tested:** the suite runs on every pull request and every push to
  `main`, on Ubuntu with Python 3.10, against a stand-in for Fuseki. Tests that
  need a real Fuseki or Fluree server are skipped there. See [Tests](#tests).
- **How to get it:** from this repository. There is no PyPI package, tagged
  release or GitHub release yet.

---

## Scope

This began as a port of v2.10.0 of the Node bridge and has gone well beyond it.

| Area | What is here |
|---|---|
| Access | Bearer, identity-bound and proxy tokens; GitHub OAuth + PKCE on the remote MCP transport; People, Roles, personas and per-graph grants; time-limited delegations; per-fluent grants; an audit log |
| SPARQL and graphs | Select / construct / update with endpoint guards and graph-level access checks; GSP push (merge and replace), get, drop, list with counts; Turtle 1.2 and JSON-LD |
| SHACL | A write gate with delta mode, on-demand validation, and stored validation reports |
| Holons | `get_holon` → DataBook, with `subPropertyOf*` role discovery; `create_holon`; a [catalog](docs/architecture/holon-catalog-plan.databook.md) giving each holon its own graphs; [lifecycle](docs/architecture/holon-lifecycle.databook.md) and succession; [focus](docs/architecture/holon-focus.databook.md); portals between holons |
| Fluents | Single and all-or-none updates, recorded in an events ledger; prior values |
| DataBooks | Parse, render, and conversion to and from RDF, through the shared `databook` library |
| Stored definitions | Named queries (`hb:` and `hquery:`), [named projections](docs/named-projection-architecture.databook.md), and named rules — Append / Replace / Sync / Supersede — with optional SHACL checks |
| Pipelines and ingest | Manifests run in dependency order; ingest from a payload or a URL; `hb:Message` status polling; [packets that say how they want to be processed](docs/architecture/packet-ingestion.databook.md) |
| Automation | A scheduler with gates, ODRL caps, provenance and quarantine; an `LLMInvocation` proposer; triggers; candidates held for review; an outbound gateway to agents |
| Projection hooks | Watermarked deltas, pull and webhook, with a delivery sweeper |
| Datasets | List, switch, create, claim, snapshot, restore, export, full-text index, Fuseki restart |
| Working store | A private copy of graphs to edit, compare and push back |
| MCP | 153 tools over stdio, `/mcp` and `/sse` |

Not here:

- **Dropping a dataset.** Left out on purpose: nothing in the bridge could undo it.
- **From the Node bridge:** GitHub push and delete endpoints, the federated network
  registry, the admin console, and the file-watching restart.

Fuseki is the backend this README describes. The store client can also address
a Fluree 4 server (`STORE_KIND=fluree`), but that support is partial: stored
validation reports, for one, are Fuseki only.

---

## Install and run

You need Python 3.10 or later, git, and an Apache Jena Fuseki that is already
installed. Two scripts do the clone, the virtual environment, the install and a
starter `.env` for you: `scripts/build-holonbridge-ubuntu.sh` (Ubuntu and Debian)
and `scripts/build-holonbridge-windows.ps1`. The
[setup guide](holon-bridge-python-setup.databook.md) explains them and the main
settings, and `.env.example` describes the rest.

By hand, on Linux or macOS:

```bash
git clone https://github.com/kurtcagle/holon-bridge-python.git
cd holon-bridge-python
python3 -m venv .venv
source .venv/bin/activate
pip install -c constraints.txt -e ".[mcp,shacl,dev]"
cp .env.example .env
```

On Windows, in PowerShell:

```powershell
git clone https://github.com/kurtcagle/holon-bridge-python.git
cd holon-bridge-python
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -c constraints.txt -e ".[mcp,shacl,dev]"
Copy-Item .env.example .env
```

Most routes need to know who is calling, so give yourself a token that is bound
to your own login. Generate one, in hexadecimal because a token in
`IDENTITY_TOKENS` may not contain `=`:

```
python -c "import secrets; print(secrets.token_hex(32))"
```

Then set these in `.env`, which both processes load by themselves (see "One
shared `.env`" below). The second line lets the local MCP server act as you:

```
IDENTITY_TOKENS=<your-token>=<your-github-login>
HOLONBRIDGE_MCP_TOKEN=<your-token>
```

Start Fuseki in a terminal of its own, if it is not already up:

```
fuseki-server --update --loc /path/to/data /ds
```

A new dataset has no People in it, so nobody can sign in yet. Make yourself its
owner, once, and start the bridge:

```
holonbridge-bootstrap-admin --slug <short-name> --name "<Your Name>" --github-user <your-github-login>
holonbridge                     # listening on 127.0.0.1:3031
```

Smoke test, in bash:

```bash
export HB=http://localhost:3031
export HBTOK="<your-token>"

curl -s "$HB/health"
curl -s -H "Authorization: Bearer $HBTOK" "$HB/endpoint"
curl -s -H "Authorization: Bearer $HBTOK" "$HB/graphs"
```

or in PowerShell:

```powershell
$env:HB = "http://localhost:3031"
$env:HBTOK = "<your-token>"
$h = @{ Authorization = "Bearer $env:HBTOK" }

Invoke-RestMethod "$env:HB/health"
Invoke-RestMethod "$env:HB/endpoint" -Headers $h
Invoke-RestMethod "$env:HB/graphs"   -Headers $h | Select-Object -Expand graphs
```

`/endpoint` answering 401 `no Person found` means that the bootstrap step has not
run for this dataset, or that the login in `.env` is not the one it was given.

With a shared `BEARER_TOKEN` instead, the caller also has to send an
`x-holon-animus-id` header naming their login. "Credentials" below says how the
kinds of token differ.

To update a server, see [deploy/aws-update](deploy/aws-update/README.md).

---

## Endpoints

A running bridge also lists every route, with its parameters, at `/docs`. Most routes need a
bearer token and a caller who resolves to a Person in the dataset; a missing or unknown caller is
a 401.

### Connection and identity

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness. No token required. |
| `GET` | `/endpoint` | Active bank, dataset, resolved graph IRIs, backend reachability, your persona |
| `GET` | `/endpoints` | All configured banks |
| `POST` | `/endpoint` | Switch the active bank, for every caller |
| `POST` | `/endpoints/reload` | Re-read `~/.holonbridge/config.json` |
| `GET` | `/whoami` | The resolved Person, persona, and act_as state for the caller's credential |
| `GET` | `/persona/list` | Personas in this dataset, and whether the caller holds a Home under each |
| `POST` | `/persona/switch` | Set the caller's own active persona override (self-service) |
| `GET` | `/focus` | Which avatar you read as, where it is and as of when |
| `POST` | `/focus` | Save your focus for this dataset |
| `GET` | `/focus/avatars` | Every avatar in the dataset; the default is flagged |

### People and access

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/admin/person` | Create a Person, external identity, and optional Role |
| `GET` | `/admin/persons` | Every Person, with identities, roles, status, write/replace grants |
| `POST` | `/admin/role/grant` | Grant an existing Person a Role, standalone |
| `POST` | `/admin/role/revoke` | Retract a Role grant; refuses to strip the last admin |
| `POST` | `/admin/write/grant` | Grant `grantsWrite`/`grantsReplace` on one target |
| `POST` | `/admin/write/revoke` | Retract a write/replace grant |
| `POST` | `/admin/person/deactivate` | Revoke all access, mark inactive; identity stops resolving |
| `POST` | `/admin/person/reactivate` | Clear the inactive marker; access is not reimplied |
| `POST` | `/admin/persona/assign` | Mint a Home for an existing Person under a Persona |
| `POST` | `/admin/act-as` | Admin-only impersonation for exercising real grant checks |
| `POST` | `/admin/cease-acting-as` | Clear an active act_as override |
| `GET` | `/delegation` | Delegations you gave or received |
| `POST` | `/delegation` | Share your own persona graphs with someone, for a limited time |
| `POST` | `/delegation/revoke` | End a delegation; the delegator, the delegate or an admin may |
| `GET` | `/fluent-grant` | Per-fluent write grants. Admin only, as are the next two |
| `POST` | `/fluent-grant` | Let one Person write the fluents you name, and nothing else |
| `POST` | `/fluent-grant/revoke` | End a per-fluent grant; the record is kept |

### SPARQL, graphs and validation

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/sparql/select` | SELECT / ASK → SPARQL JSON |
| `POST` | `/sparql/construct` | CONSTRUCT / DESCRIBE → Turtle, or JSON-LD with `format=json-ld` |
| `POST` | `/sparql/update` | UPDATE against the update endpoint |
| `GET` | `/graphs` | Named graphs with triple counts, `?filter=` substring |
| `GET` | `/graph?iri=` | Fetch a named graph as Turtle, or JSON-LD with `format=json-ld` |
| `POST` | `/graph/push` | Ingest Turtle (or JSON-LD with `format=json-ld`); `mode=merge\|replace`; optional SHACL gate |
| `DELETE` | `/graph?iri=` | Drop a named graph |
| `POST` | `/graph-op` | CLEAR, DROP, CREATE, COPY, MOVE, ADD |
| `POST` | `/validate` | SHACL report; `mode=auto\|full\|delta`. Needs read or write access to the graphs it names |
| `POST` | `/validation-report` | Validate graphs as stored and keep the report in the holon's report graph |
| `GET` | `/validation-report/location` | Where a holon's validation reports are stored |

### Holons, fluents and portals

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/holon?iri=` | Holon projected as a DataBook |
| `POST` | `/holon` | Create a holon from a DataBook, or merge into one |
| `GET` | `/holon/lifecycle?iri=` | Current state: Active, Inactive or Tombstoned |
| `POST` | `/holon/lifecycle` | Change that state; an inactive holon's fluents cannot change |
| `POST` | `/holon/succeed` | Close a holon and open a successor that carries its final state forward |
| `POST` | `/message/create` | Submit AssertionEvents, as a DataBook, to the events graph |
| `POST` | `/fluent/update` | Change a fluent's value, recorded in the events ledger |
| `POST` | `/fluent/update-many` | Several fluent changes as one transaction: all or none |
| `GET` | `/fluent/{id}/prior` | The value a fluent held before its current one |
| `GET` | `/portals`, `/portal/{id}` | Registered portals between holons |
| `POST` | `/portal` | Register a portal |
| `POST` | `/portal/{id}/status` | Change a portal's status |
| `DELETE` | `/portal/{id}` | Remove a portal; needs replace on the registry |
| `POST` | `/portal/{id}/traverse` | Cross a portal, if its lock lets you |
| `GET` | `/catalog/holons` | Every catalogued holon in the dataset |
| `GET` | `/catalog/holon/{holon}` | One catalogued holon, by IRI or slug, with its graphs and references |
| `POST` | `/catalog/holon` | Catalogue a new holon. Admin only, as is every catalog change |
| `POST` | `/catalog/adopt` | Catalogue a holon over graphs the dataset already has |
| `POST` | `/catalog/holon/{holon}/extract` | Move subjects out of a holon into a new, subordinate one |
| `POST` | `/catalog/holon/{holon}/read-access` | Restrict or reopen reads of a holon's graphs |
| `POST` | `/catalog/holon/{holon}/graph` | Declare one more graph for a role |
| `POST` | `/catalog/graph/retire` | Take a graph out of use; its data stays |
| `POST` | `/catalog/holon/{holon}/reference` | Let a holon see a graph it does not own |
| `DELETE` | `/catalog/holon/{holon}/reference` | Remove one such reference |
| `POST` | `/sequence/mint` | Mint the next identifier |
| `GET` | `/sequence/{name}` | Current counter value without advancing |

### DataBooks and media

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/databook/to-rdf` | Describe a whole DataBook as RDF, prose and blocks in order |
| `POST` | `/databook/from-rdf` | Render the DataBook such a description stands for |
| `POST` | `/databook/store` | Write a DataBook into a graph of its own, replacing the last version |
| `GET` | `/databook/render` | Read a stored DataBook back as Markdown |
| `GET` | `/databook/sequence` | Its segments, in order |
| `POST` | `/media/fetch` | Fetch an image, audio or video file as base64, under the `/ingest` URL policy |

### Named queries, projections and rules

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/named-queries` | Registered queries, `?vocabulary=hb\|hquery`, `?filter=` |
| `GET` | `/named-query/{id}` | Full definition including the SPARQL body |
| `GET` | `/named-query/{id}/schema` | SHACL shape of the query's parameters |
| `POST` | `/named-query` | Register or overwrite a query, in the `hb:` vocabulary |
| `DELETE` | `/named-query/{id}` | Remove a query; needs replace on the registry |
| `POST` | `/named-query/{id}/run` | Bind parameters and execute; `dry_run` returns the bound query |
| `POST` | `/named-queries/reload` | Discard the cached registry |
| `GET` | `/named-projections`, `/named-projection/{id}` | Registered projections: a named query paired with a prompt template |
| `POST` | `/named-projection` | Register or overwrite a projection |
| `DELETE` | `/named-projection/{id}` | Remove a projection; needs replace on the registry |
| `POST` | `/named-projection/{id}/run` | Run its query and return the results with the prompt |
| `POST` | `/named-projections/reload` | Discard the cached registry |
| `GET` | `/named-rules` | Registered rules, `?rule_status=` |
| `GET` | `/named-rule/{id}` | Full definition including the CONSTRUCT body |
| `POST` | `/named-rule/{id}/run` | Materialise; `write_mode` override, `dry_run`. A rule with `hb:validateWith` is checked first: 422 on a violation |
| `POST` | `/named-rules/run` | Fire every active rule once, in order |
| `POST` | `/named-rules/reload` | Discard the cached registry |

### Pipelines and ingest

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/pipelines` | Registered manifests |
| `GET` | `/pipeline/{id}` | Manifest nodes, resolved run order, warnings |
| `POST` | `/pipeline` | Register a manifest into its own graph |
| `DELETE` | `/pipeline/{id}` | Drop a manifest and its index entry |
| `POST` | `/pipeline-run` | Run in dependency order; `wait` for inline |
| `POST` | `/pipeline/{id}/propose-candidate` | Hand back Turtle made outside the bridge, for review |
| `POST` | `/ingest` | Land a payload, then optionally run a pipeline |
| `GET` | `/message/{id}` | Status of an asynchronous run |
| `GET` | `/messages` | Recent runs |

### Scheduler

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/scheduler/status` | Running state, counts, in-flight tasks |
| `GET` | `/scheduler/tasks` | Scheduled tasks, `?task_status=` |
| `GET` | `/scheduler/task/{id}` | Full task definition |
| `POST` | `/scheduler/task` | Create a task |
| `POST` | `/scheduler/task/{id}/status` | Suspend, resume, deprecate |
| `POST` | `/scheduler/task/{id}/fire` | Fire now, tagged `manual` |
| `GET` | `/scheduler/activity` | Firing records; `since` needs a timezone |
| `GET` | `/scheduler/quarantine` | Proposals held back by validation |
| `POST` | `/scheduler/reload` | Re-read tasks and personas |
| `POST` | `/scheduler/tick` | Run one pass immediately |

### Triggers and candidates

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/named-triggers` | Registered triggers, `?trigger_status=` |
| `GET` | `/named-trigger/{id}` | One trigger |
| `POST` | `/named-trigger` | Register or overwrite a trigger (checked as below) |
| `POST` | `/named-trigger/{id}/status` | Suspend, resume, deprecate (resuming re-checks) |
| `DELETE` | `/named-trigger/{id}` | Remove a trigger; needs replace on the registry |
| `POST` | `/named-trigger/{id}/evaluate` | Evaluate this one trigger now |
| `POST` | `/named-triggers/reload` | Re-read the trigger registry |
| `GET` | `/candidates`, `/candidate/{id}` | Proposals waiting for a person |
| `POST` | `/candidate/{id}/approve` · `/reject` | Merge a proposal into its graph / refuse it |

### Agent calls

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/agent-endpoints`, `/agent-endpoint/{id}` | Registered agent endpoints (credential *references* only) |
| `POST` | `/agent-endpoint` | Register or overwrite an endpoint; needs write on the agents graph |
| `POST` | `/agent-endpoint/{id}/status` | Active / Suspended / Deprecated (Active re-checks egress and credentials) |
| `DELETE` | `/agent-endpoint/{id}` | Remove an endpoint; needs replace on the agents graph |
| `POST` | `/agent-endpoints/reload` | Re-read the agent registry |
| `POST` | `/agent-call` | Place a call: recorded with its exact body, **nothing sent** |
| `GET` | `/agent-calls`, `/agent-call/{id}` | The ledger; the detail shows the request body |
| `POST` | `/agent-call/{id}/approve` · `/reject` · `/retry` | Send the stored body once / refuse it / resend a failed one |
| `POST` | `/agent-calls/dispatch` | Send calls a policy approved (the `agent-dispatch` job does this on a timer) |

### Projection hooks

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/projection/hooks` | Registered hooks, with problems flagged |
| `GET` | `/projection/hook/{id}` | Hook detail and watermark size |
| `POST` | `/projection/hook` | Register a hook |
| `POST` | `/projection/hook/{id}/status` | Suspend, resume, deprecate |
| `DELETE` | `/projection/hook/{id}` | Drop a hook and its watermark |
| `POST` | `/projection/hook/{id}/run` | Compute the delta and deliver it |
| `POST` | `/projection/hook/{id}/reset` | Clear the watermark |
| `GET` | `/projection/deliveries` | Delivery log, filterable |
| `GET` | `/projection/delivery/{id}` | One delivery; pending ones carry the envelope |
| `POST` | `/projection/delivery/{id}/ack` | Applied — advance the watermark |
| `POST` | `/projection/delivery/{id}/reject` | Not applied — keep the watermark |
| `POST` | `/projection/sweep` | Reclaim deliveries never acknowledged |

### Datasets, backups and the audit log

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/datasets` | Datasets the backend actually hosts, per Fuseki's own admin API |
| `GET` | `/datasets/{name}` | Confirm one dataset exists; its graph-role IRIs |
| `POST` | `/datasets` | Create an empty dataset. There is no route to drop one |
| `POST` | `/datasets/{name}/text-index` | Preview or add a full-text (Lucene) index; takes effect when Fuseki restarts |
| `POST` | `/admin/dataset/initialise` | Become the owner of a dataset that has none |
| `POST` | `/admin/dataset/shapes` | Put the bundled shapes into an empty shapes graph |
| `POST` | `/admin/dataset/snapshot` | Save the active dataset to files on the bridge's host |
| `GET` | `/admin/dataset/snapshots` | List its snapshots, newest first |
| `POST` | `/admin/dataset/pin-default` | Keep one snapshot as the default backup, outside rotation |
| `POST` | `/admin/dataset/restore` | Put a snapshot back into an empty dataset |
| `POST` | `/admin/dataset/export` | Write the dataset as one zipped TriG file |
| `GET` | `/admin/dataset/exports` | List its exports |
| `POST` | `/admin/dataset/export/{id}/link` | Make a fresh, expiring download link |
| `GET` | `/admin/dataset/export/{dataset}/{id}/download` | Download an export on such a link |
| `GET` | `/admin/backend/status` | Datasets and their kinds, running Fuseki tasks, last restart |
| `POST` | `/admin/backend/restart` | Preview a Fuseki restart, or do it with `commit` and rebuild in-memory datasets |
| `GET` | `/audit` | The audit log, newest first. Admin only, as are the routes below |
| `GET` | `/audit/level` | The audit level in force, and what set it |
| `POST` | `/audit/level` | Set the level to `mutations`, `standard` or `default` |
| `POST` | `/audit/suspend` · `/resume` | Lower auditing for a limited time, with a reason / end that early |

### Working store

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/working` | What your working store holds, and usage counts |
| `POST` | `/working/check-out` | Copy a graph in, or refresh a copy |
| `POST` | `/working/query` · `/update` | SPARQL on the store; changes nothing in Fuseki |
| `GET` | `/working/changes?graph=` | What a copy adds and removes |
| `POST` | `/working/push` | Send a copy's changes to its source, all or nothing (`dry_run`) |
| `POST` | `/working/discard` | Throw away one graph, or everything |

Example push:

```powershell
$body = @{
  turtle    = Get-Content .\sensors.ttl -Raw
  graph_iri = "urn:bridgerton:holons"
  mode      = "merge"
} | ConvertTo-Json

Invoke-RestMethod "$env:HB/graph/push" -Method Post -Headers $h `
  -ContentType "application/json" -Body $body
```

---

## Design notes

### Turtle 1.2 is passed through, not parsed

`rdflib` reads Turtle 1.1. Jena 6.0 reads Turtle 1.2, triple terms
included. So `PARSE_MODE=passthrough` is the default and payloads reach Jena
byte-for-byte; Jena is the syntax authority. `PARSE_MODE=local` buys a
faster syntax error and will reject perfectly valid RDF 1.2 — use it only on
a pipeline you know is 1.1.

Where the bridge genuinely needs triples in-process, it only ever handles
SHACL reports, which are plain 1.1.

### DataBooks

`create_holon`, `create_message` and `/ingest` take a DataBook and land its first
`turtle`, `turtle12` or `json-ld` block, or the one that `block_id` names. The
reader is the [`databook`](https://pypi.org/project/databook/) library, the one
behind the DataBook CLIs. `constraints.txt` says which version the server gets.

- A block marked `mode=printed`, `hidden` or `reference` is there to be read. It
  never lands.
- `/ingest` lands that one block and no other. When the DataBook has more RDF
  (`turtle`, `turtle12`, `json-ld`, `trig` or `shacl`), `warnings` names those blocks.
- Older forms are read in full: ids inside the fence, and a header in a
  `<script>` element. The answer then has `warnings` that name them.
- A fence that is never closed, or one id on two blocks, is a warning here.
  `/databook/*` refuses both.

### JSON-LD

The store speaks Turtle; JSON-LD is converted at the bridge's edge and nowhere
else (`holonbridge/jsonld.py`).

**In.** `POST /graph/push` takes `"format": "json-ld"` with the document in
`data` (or `turtle`; exactly one of the two). MCP: `push_json_ld`. A DataBook
`json-ld` block for `create_holon` / `create_message` goes through the same
code. rdflib parses it and Fuseki still receives only `text/turtle`. Three
refusals, each an error rather than a quiet loss:

- A `@context` given as a URL is refused (rdflib would otherwise fetch it from
  the bridge's network position, before authorisation). The operator can set
  `JSONLD_FETCH_CONTEXTS=true`: each context is then fetched through the
  `FETCH_ALLOWLIST` egress policy and size cap `/ingest` uses, inlined, and
  followed up to three levels. `@import` is refused either way.
- A document containing named graphs is refused, naming them; only a
  default-graph document can go into the one graph you choose.
- A document that converts to no triples is refused. JSON-LD drops any key its
  context does not map, so a context-less document can convert to nothing; with
  `mode=replace` that would erase the graph. A document where only *some* keys
  are unmapped still loses those keys without error — that is what JSON-LD
  expansion does — so give it a `@context` or `@vocab` and check the result.

**Out.** `POST /sparql/construct` and `GET /graph` take `format=json-ld`
(MCP: `sparql_construct`'s `format`). `jsonld_form` is `compact` (default; the
result's own prefixes become the `@context`) or `expanded` (full IRIs, no
context). The response header `X-JSONLD-Engine` says which engine wrote it.
The default engine is rdflib. `JSONLD_OUTPUT_ENGINE=jena` asks Fuseki for
`application/ld+json` and falls back to rdflib if Fuseki answers 400, 406, 415
or 501 or returns something that is not JSON; any other Fuseki failure is
returned, not retried. JSON-LD cannot express RDF 1.2 triple terms: a result
containing one is a 422 that points back at `format=turtle`. `JSONLD_MAX_BYTES`
(5 MB) caps documents read and produced; larger is a 413.

Authorisation is unchanged: a read is checked before anything is fetched or
converted, and `format` changes only how a permitted result is written.

Tested against a stub Fuseki. The `jena` engine and Jena's JSON-LD writer
have not been run against a live Fuseki.

### One `Conn` per request

`holonbridge/conn.py` resolves the bank, the dataset, and the override in
one place; `require_conn` is the only way a handler obtains it. A route that
forgets the override cannot exist, because a route that forgets the
dependency has no connection at all.

`X-Dataset-Override` retargets the dataset, never the server, and the name
is validated against a path-safe character set. Anything that would refresh
process-global state must check `conn.overridden` first.

### Graph naming lives in one function

`conn.graph(role)` returns `urn:{dataset}:{role}` for each known role
(`GRAPH_ROLES` in `holonbridge/conn.py`), or `urn:{bank}:{dataset}:{role}` for a
dataset its bank lists in `bankScopedDatasets`. A catalogued holon's own graphs
are named from the holon instead: `{holon IRI}:g:{role}:{n}`.

This is the convention that `urn:data:*` datasets break, and breaking it is
what makes the SHACL gate unarmable — a shapes graph the resolver cannot
find is an empty shapes graph, and an empty shapes graph either rejects
everything or validates nothing. Unknown roles raise rather than silently
producing an IRI nobody has ever written to.

### Dataset listing is separate from the configured banks

`/endpoints` (and `list_banks` in MCP) reports the bridge's own
configured banks — an *intention*: "connect to this server, use this
dataset." `/datasets` (`list_datasets`) asks Fuseki's `/$/datasets` admin API
what it actually hosts — the *observation*. The two disagreeing is normal
and worth being able to see: a bank naming a dataset that was renamed or
never created looks identical to a working one until something reads from
it and comes back empty, which is exactly the failure `GET /datasets/{name}`
exists to catch before it happens — `switch_dataset` calls it first, so a
typo returns what's actually available rather than silently pointing every
subsequent call at an empty dataset.

`switch_dataset` sets `X-Dataset-Override` on the caller's later MCP calls,
rather than taking a `dataset` argument on every tool. Switching is a session
gesture — "I'm working on `bridgerton` now" — not something to repeat on every
call. The choice belongs to the signed-in login, not to the process: two people
on one remote MCP server do not see each other's switch. It is saved to disk, so
it survives a restart, unless `HOLONBRIDGE_DATASET` is set, which wins at every
start. Callers with no login of their own (stdio, or the static
`MCP_INBOUND_TOKEN`) share one choice. `switch_bank` works the same way.

Creating a dataset is a separate route with its own gate (see "Creating a
dataset" below). Dropping one is deliberately not exposed: it is the destructive
half, and nothing in the bridge can undo it.

### User administration -- grant, revoke, deactivate

The ACL model (`acl.py`) has always been: a Person resolves from an
external identity (`resolve_person`, driving `require_animus`); a Person
holds zero or more Roles; a Role grants ReadGrant/InvokeGrant scoped to a
Persona or a named query/rule; write and replace access are never
role-based -- only an explicit `holon:grantsWrite`/`holon:grantsReplace`
naming that exact (person, target) pair allows them, apart from the
narrower grants at the end of this section; and a narrowly-held admin Role bypasses every check unconditionally, as a break-glass
capability rather than a role competing for access the ordinary way.

Through 2026-09-01 the only way to *create* any of this was
`POST /admin/person` (Person + identity + one optional Role, at creation
time only) and `POST /admin/persona/assign` (a Home under an existing
Persona). There was no way to grant a Role after the fact, no way to
create or remove a `grantsWrite`/`grantsReplace` edge at all outside
hand-written SPARQL, no way to revoke anything, and no way to see, in one
call, who currently holds what -- auditing "who can do what" meant
writing the same queries `acl.py` runs internally, by hand, against a
graph a caller may not even be able to name.

`POST /admin/role/grant` and `POST /admin/role/revoke` close the first
gap: standalone Role assignment/retraction for a Person who already
exists, using the identical Turtle shape `create_person`'s own `role`
field already used, so a Role granted here is indistinguishable from one
granted at creation time. `POST /admin/write/grant` and
`POST /admin/write/revoke` do the same for the `grantsWrite`/
`grantsReplace` axis specifically -- this was the one thing `create_person`
*never* touched at all, at any point, since writes are deliberately kept
out of the Role/grants machinery. `GET /admin/persons` closes the read
gap: Person, external identities, Roles, and write/replace grants, walked
in one call.

Both revoke routes return `{"ok": false, "note": "not_found: ..."}`
rather than a 4xx when the thing being revoked was never held -- the same
convention `assign_persona` already used for "no such Persona"/"no Home
here": an ordinary, expected outcome, not an error worth a status code
for.

**Revoking a Person's last admin Role is refused**, by both
`revoke_role` and `deactivate_person` below. The admin bypass has no
ordinary-Role fallback underneath it, so a dataset with zero admins left
has no route back in through the REST API at all -- only
`holonbridge-bootstrap-admin`, run by hand directly against Fuseki, the
same chicken-and-egg bypass `bootstrap.py` exists for in the first place.
Refusing here is cheaper than ever needing that. The guard is a
check-then-act read followed by a write, not a transactional
compare-and-set -- two concurrent admins simultaneously revoking *each
other's* admin Role would each see "another admin still exists" and both
proceed, the same TOCTOU shape `write_turtle_to_graph` and
`sequence.py`'s mint already had to close elsewhere in this codebase.
Worth knowing about; not fixed here, since it needs the same kind of
compare-and-set the sequence minter uses, which is more machinery than a
first pass at admin routes warranted.

**Removing a user is `POST /admin/person/deactivate`, not deletion.** A
Person is referenced from provenance -- a past `act_as`'s `real_person`,
a scheduler firing, an authored holon -- that should never be left
dangling just because someone's access ended. Deactivation instead: (1)
retracts every `holon:hasRole` edge the Person holds, (2) retracts every
`holon:grantsWrite`/`holon:grantsReplace` edge naming them, and (3)
asserts `holon:status "inactive"` -- all three in one semicolon-joined
SPARQL Update request, never several separate `client.update()` calls,
for the identical reason the named-rule Replace-mode fix (`#12`/`#14`,
above) landed on one atomic request: splitting a logical multi-step write
into separate HTTP calls is exactly what let a concurrent execution
interleave and lose data there, and nothing about that risk is specific
to named rules.

Step 3 is what actually locks the door, and it required one change to
`acl.py`: `resolve_person` now treats a Person carrying
`holon:status "inactive"` exactly like an external id that never
resolved -- `None`, not a Person with no Roles. Since `require_animus`
builds every caller's `Animus` through `resolve_person`, a deactivated
caller gets a 401 on their very next request, on *any* route, not only
admin-gated ones. Steps 1 and 2 are belt-and-suspenders for anything that
still consults Roles or grants directly instead of going through identity
resolution -- `act_as` is the one route that does: `build_animus_as`
never itself checks `holon:status`, so `POST /admin/act-as` now carries
its own `FILTER NOT EXISTS { ... holon:status "inactive" }` in its
target-existence check, refusing to let an admin impersonate a
deactivated Person even though that Person's own real login no longer
could.

`deactivate_person` also refuses to deactivate the caller's own real
identity (`animus.real_person`) -- self-locking an admin out mid-session,
with no route back in but the direct-Fuseki bootstrap bypass, is not a
mistake this should let happen silently.

`POST /admin/person/reactivate` clears the `inactive` marker and nothing
else. Roles and write/replace grants that deactivation stripped are not
reimplied -- a reactivated Person has no access again, exactly like a
fresh `create_person` call with no `role`, and getting any back is a
separate, explicit `grant_role`/`grant_write` call. Silent automatic
restoration of "whatever they had before" is the kind of thing that reads
fine right up until it's the wrong call.

The identity shape (`shapes/identity.ttl`) grew one more optional
property to match: `holon:status`, `sh:in ("active" "inactive")`,
`maxCount 1`. Deliberately not `sh:minCount 1` -- absence means active,
so every Person created before this shipped, and every dataset that
never adopts deactivation at all, stays conformant with no backfill
needed.

**Three narrower ways to share access** have been added since:

- **A delegation** (`POST /delegation`) is self-service: a Person shares the
  graphs they hold under a persona with someone they choose, to read or to write,
  for 7 days by default and 90 at most. It never covers replace.
- **A holon-level grant** is `holon:grantsWrite` on a catalogued holon, and covers
  the graphs that holon owns. `holon:grantsRead` does the same for a holon whose
  reads an administrator has restricted.
- **A fluent grant** (`POST /fluent-grant`) lets one Person write the fluents it
  names, through the fluent routes only.

### Delta-mode SHACL

Full validation of a merged graph makes every write answerable for the whole
target: one pre-existing violation blocks all subsequent writes, which is
why gates get switched off. Delta mode validates the target, validates the
target merged with the payload, and reports only the difference.

The merge happens in a per-request scratch graph via server-side `COPY` and
GSP `POST` — no Turtle round trip through the bridge — and the scratch graph
is dropped in a `finally`.

Consequence worth knowing: delta mode needs a `target_graph`. Validating a
payload in isolation is a different question and will flag cross-references
the target graph would have satisfied. `/validate` with `mode=auto` picks
delta whenever a target is supplied.

**Writing a constraint that is "one per graph".** Delta mode validates the
target graph as one flat graph, so a SPARQLConstraint should be written
against that graph and not reach for `GRAPH ?g`:

```sparql
SELECT $this ?other
WHERE { ?other a holon:Home . FILTER (?other != $this) }
```

This enforces "at most one `holon:Home` in the graph being written to" — the
usual per-persona or per-user singleton — and it is what a write is checked
against. Homes in other graphs do not conflict, which is deliberate. A
constraint that genuinely spans graphs (uniqueness across the whole dataset,
say) cannot be enforced by Jena's SHACL service, so a shapes graph containing
a `GRAPH` inside any `sh:select` or `sh:ask` is refused outright, with the
offending shape named, on every gated path: `push_turtle`, `/validate`,
pipeline and scheduler validation, and fluent transitions. The check is a
keyword scan, so it also fires on a deactivated shape, or one that only
mentions `GRAPH` in a comment.
[#60](https://github.com/kurtcagle/holon-bridge-python/issues/60) tracks
enforcing constraints that do span graphs.

**Three bugs found live against real shapes, none reachable from the unit
suite, all fixed.** Worth stating plainly rather than folding quietly into
the design description above, because each one changed what "the gate is
armed" actually meant.

*A write to a graph that doesn't exist yet used to 404.* `COPY SILENT` from
a nonexistent target copies nothing, so the scratch graph was never created,
and asking Jena to validate a graph it had never seen returned "No data
graph" instead of an empty report — on exactly the write where validation
matters most, the first one. Fixed: the baseline now checks for content with
an `ASK` before attempting the copy, and validates the target in place
rather than through a scratch copy at all.

*`sh:Warning` used to block writes.* Only `sh:Violation` does now, with
absent severity still defaulting to Violation per spec. A shape author
reaches for Warning specifically when a constraint cannot be fully checked
at write time — a range check needing another graph, say — and treating it
as blocking discarded that intent while also rejecting the write. The
response now reports `violations` and `warnings` as separate counts.

*Replace mode was validated as if it were a merge — the more serious of the
three.* The gate copied the target into a scratch graph and merged the
payload in, which is correct for `merge` (the post-write state genuinely is
target plus payload) and wrong for `replace` (the post-write state is the
payload alone). Validating the union hid every violation caused by
*removal*: a required property deleted by the replace was still sitting in
the union, satisfying its own `minCount` on behalf of a payload that had
dropped it. Demonstrated live — replaced a conforming `Book` with one
missing its required `rdfs:label`, the gate reported `conforms: true,
violations: 0`, and the write landed. The graph then violated its own shapes
with a clean bill of health, which is a worse failure than refusing a good
write would have been. Fixed: both `validate_full` and `validate_delta` take
`write_mode`, and under `replace` the scratch graph holds the payload alone —
no `COPY`. Wired through `/graph/push` and `/ingest`, which had the
identical hole.

### Role discovery instead of hardcoded predicates

`get_holon` finds neighbours through `?predicate rdfs:subPropertyOf* holon:isPartOf`
and the same for `holon:isConnectedTo`. A domain that models
`geo:administrativePartOf` navigates without the bridge knowing the term
exists. The generated queries ship inside the returned DataBook, so a
projection is reproducible from the artefact alone.

Canonical namespace throughout is `https://w3id.org/holon/`.

### Two named-query vocabularies, one reconciliation point

`hb:` (`https://w3id.org/holonbridge/`) is the bridge's own original scheme.
`hquery:` is the HGA Named Query Specification. Both register a query, a
body, and parameters — but the difference between them survives loading, so
it cannot be normalised away at load time.

`hb:` bodies carry `{{placeholder}}` tokens and want string substitution.
`hquery:` bodies carry ordinary SPARQL variables and want them bound. Running
an `hquery:` query through `{{...}}` substitution matches nothing, so the
query executes unparameterised and returns every row — a wrong answer with no
error, which is worse than a failure. Every loaded query therefore carries
its vocabulary and binding dispatches on it.

Binding for `hquery:` appends a `VALUES` clause. SPARQL's grammar places
`ValuesClause` after the whole query form, past ORDER BY and LIMIT, so this
needs no parsing of the body and cannot corrupt a well-formed query.
Unsupplied parameters stay unbound, preserving the "omit for all" behaviour
HGA queries rely on. Undeclared parameters are rejected rather than ignored:
an undeclared VALUES variable does not error, it quietly constrains nothing,
so a typo would silently run a query nobody meant.

Two departures from the Node version worth your eye:

- **Class matching is by local name.** The loader takes anything typed
  `*NamedQuery` in the registry graph and derives the vocabulary from that
  type's namespace, rather than hardcoding predicate IRIs per scheme.
  Properties match by local name too. This tolerates the schemes differing in
  spelling and survives a third being added; the cost is that another
  vocabulary also called `NamedQuery` would be picked up. `QUERY_CLASS_SUFFIX`
  in `named_queries.py` is where to tighten it if that matters.
- **Duplicate ids are reported, not silently resolved.** When both schemes
  register the same id, the `hquery:` definition wins and the shadowed one is
  named in `warnings`. A duplicate id is a registry bug and should be visible.

### Parameters are a security boundary

Every caller-supplied value passes through `params.render_term`, which emits
a complete escaped SPARQL term or raises. Datatypes come from the registry's
declarations, never inferred from the Python type of the argument — a query's
behaviour should not depend on how a caller happened to type a value.

`xsd:dateTime` without a timezone is refused outright. Comparison against
timezone-qualified values is indeterminate within ±14 hours, so a
recent-window filter silently returns nothing while a distant one works.
Guessing UTC on the caller's behalf would hide that; the error explains it.

Write a placeholder on its own, never inside quotes: a value is rendered as a
complete term, quotes included.

### Running a stored query takes the access to do what it does

A stored query runs as the bridge, so `run` asks what the caller may do. For a
read, the caller needs read access to every graph the query reads, as if they
had sent the same text to `/sparql/select`: its target graph counts, and so does
a graph that a parameter supplies. Only an administrator can run one over graphs
it does not name (`GRAPH ?g`). Named projections and projection hooks ask the
same.

An update is different, so that people can be given one without being given its
graph. It was checked against whoever registered it, and reaching it is enough.
That holds only where its definition says which graphs it touches. Where a
parameter picks one, the caller needs write access to that graph.

### The comment stripper is a scanner, not a regex

Classifying a query means finding the first keyword past the prologue, which
means stripping comments. Nearly every RDF namespace ends in `#`, so a regex
that cuts at the first `#` truncates `<...XMLSchema#>` and everything after
it on that line, turning a valid update into an unclassifiable fragment. The
scanner in `sparql_kind.strip_comments` tracks IRI references and literals,
and distinguishes `<` as an IRI opener from `<` as a less-than operator.

### Rule write modes, and why Sync exists

A rule is a stored CONSTRUCT plus a target graph and a write mode.

- **Append** adds the derived triples. Nothing is removed, so a triple the
  rule no longer derives stays behind for good.
- **Replace** makes the target exactly this rule's output. Anything else in
  that graph is destroyed — a target shared with another writer is the wrong
  target for this mode.
- **Sync** reconciles: insert what is newly derived, remove what the rule used
  to derive and no longer does, leave everything else alone. This is the mode
  that makes a rule safely re-runnable.
- **Supersede** never deletes. A new value is added, and the one it replaces is
  marked as superseded with an RDF 1.2 triple term. It is for data where the
  history is the point.

Sync deletes before it inserts, and both halves are `FILTER NOT EXISTS`
against the other graph, so a triple that is still derived is never removed
and re-added.

**`Replace` could silently drop a triple — diagnosed and fixed
([#12](https://github.com/kurtcagle/holon-bridge-python/pull/12) +
[#14](https://github.com/kurtcagle/holon-bridge-python/pull/14)).** A rule
whose CONSTRUCT yields three triples had been observed landing only two under
`write_mode=Replace`, reporting `triplesAdded: 3` with no error. **Root cause:**
the `COPY` was assembled as `DROP SILENT` + `ADD SILENT` sent as *two separate
HTTP update requests* (PR #12's instrumentation split it that way to make the
intermediate state observable), which gave up the single-transaction atomicity
a one-request `COPY` gets from Jena. Under **concurrent** `Replace` executions
against the same target graph, the two requests interleave: one execution's
`DROP` lands between another's `DROP` and `ADD`, discarding triples the second
execution had already (correctly, at the time) reported as added. Sequential
firing — how it was originally tested, 300× — can't race with itself, which is
why it went undiagnosed. **Fix (#14):** `DROP SILENT` and `ADD SILENT` are sent
as one `;`-separated SPARQL Update request, executed as one Jena transaction.
Verified against 20 and 60 concurrent executions: clean last-writer-wins, zero
loss. Fixed alongside, worth having independently: `added` used to echo the
scratch count rather than measuring what actually reached the target, which is
what let the discrepancy go unnoticed in the first place.

**Nothing is parsed in-process.** The CONSTRUCT result is fetched as Turtle
and pushed straight into a scratch graph — out of Jena and back into Jena,
never through rdflib — and every write mode is then a server-side graph
operation over that scratch graph. Turtle 1.2 output survives intact, and
triple counts come from `COUNT(*)` rather than from counting lines. The
scratch graph is dropped in a `finally`, including when the CONSTRUCT times
out.

**Running a rule takes the access to do what it does.** A rule runs as the
bridge, so whoever runs it needs `holon:grantsWrite` on the graph this run
writes (`grantsReplace` as well for `Replace`, `Sync` and `Supersede`) and read
access to the graphs its CONSTRUCT reads. A `target_graph` in the request counts
as the target. Pipelines ask the same of whoever starts them, for every rule
stage, before the first one runs. Administrators need no grants, and scheduled
tasks are theirs to set up.

**A rule can name the shapes its result must meet.** Add `hb:validateWith` with
the IRI of a shapes graph, once or several times, and the bridge checks the
result before it writes. A violation is a 422 that says what broke, and nothing
is written. A rule without it runs as it always has.

```turtle
<urn:ds:named-rule:train-status> a hb:NamedRule ;
    hb:id           "train-status" ;
    hb:construct    "CONSTRUCT { ... } WHERE { ... }" ;
    hb:targetGraph  <urn:ds:trains> ;
    hb:writeMode    "Append" ;
    hb:validateWith <urn:ds:shacl> .
```

- **What is checked follows the write mode.** `Replace` and `Sync` leave exactly
  the rule's output, so the output is checked in full. `Append` and `Supersede`
  add to the target, so the two are checked together, and only a violation the
  target does not already have refuses the run, as for a push in delta mode.
  Under `Supersede` the new value is checked without the ones it replaces, which
  stay in the graph as history.
- **It holds for every way of running the rule**: one run, `/named-rules/run`,
  pipeline stages, scheduled tasks and triggers. A proposal from a reviewed
  trigger is checked when somebody approves it, unless they name a
  `shapes_graph` of their own.
- **A check that cannot be made refuses the run.** That goes for a shapes graph
  that is empty or misspelt, and for a shape the bridge cannot enforce.
- `sh:Warning` and `sh:Info` do not refuse. They come back under `validation`.
- The results quote the shapes and the data, so a caller who cannot read those
  graphs gets the counts alone. So do trigger, pipeline and scheduler records.
- Only the shapes the rule names are used. `SHACL_REQUIRED` and the context
  shapes do not apply to rules, unless a rule names those graphs.

`$this` is bound with a trailing `VALUES` clause rather than pasted in
textually. SPARQL admits a `ValuesClause` after a `ConstructQuery`, so the
binding cannot corrupt a well-formed rule, and an unbound rule keeps its "run
over every focus node" behaviour. Other parameters use `{{placeholder}}`
substitution through the same rendering path as everything else.

`/named-rules/run` is a single pass, not a fixpoint. Rules that state an
`order` run first, in it; rules that state none — or state one that will not
parse — run afterwards, so a misconfigured rule cannot preempt correctly
configured ones. A self-feeding rule such as a transitive closure needs
calling until `triplesAdded` reaches zero, and that loop is deliberately the
caller's: a non-terminating rule should not be able to hang the bridge.

Non-canonical, as in the Node bridge, pending WG IV alignment.

### Pipelines: one graph per manifest, and an order to run in

A manifest is RDF in the `build:` vocabulary — `Source`, `Stage`, `Target`
nodes joined by `build:dependsOn`. Because it is RDF rather than a build DSL,
change impact is already just `build:dependsOn+`. What a queryable manifest
still lacks is a total order and something that runs it, and that is what this
module adds.

Each manifest gets its own graph at `urn:{dataset}:pipeline:{id}`, indexed in
`urn:{dataset}:pipelines`. One manifest per graph makes it replaceable and
droppable on its own and removes any question about which triples belong to
which pipeline.

Ordering is Kahn's algorithm over `dependsOn`, with `build:order` breaking
ties among stages that are ready at once and stages declaring no order going
last — the same rule as named rules. **A cycle raises.** Kahn's algorithm
naturally just stops when it hits one, so the tempting implementation returns
a short list and runs a partial pipeline silently; the error names the stages
involved instead. Registration reports an unrunnable manifest immediately
rather than at first run.

**The bridge does not pretend to run what it cannot.** `sparql` stages
execute a named rule, `shacl` stages validate. `llm`, `human`, `external`,
`composite`, and `xslt` stages are recorded as `Deferred` with a reason. A
stage marked Completed because nothing happened would be worse than useless.
Two kinds have moved on since: an `agent` stage places a call (see "Agent
endpoints"), and an `external` stage that names a projection hook runs it. An
`llm` stage with a prompt is still `Deferred`, but its record holds the finished
prompt, and the answer comes back through
`/pipeline/{id}/propose-candidate` for a person to approve.
Where a stage and its rule disagree about the target graph, the manifest wins:
the stage says where output belongs *in this pipeline*, which may differ from
the rule's standalone default.

### Messages, and why they live in the graph

Ingest and pipeline runs return a message id immediately and the caller polls
`/message/{id}`. That only works if the record outlives the request, so
`hb:Message` records are written to `urn:{dataset}:messages` rather than kept
in memory. A restart mid-run leaves a message stuck in `Running`, which is
honest — better than a status that vanishes with the process.

The answer of `/ingest` also says what landed: the ingest stage has the number of
triples in the payload (`triplesWritten`), and `validated` and `validation` say what
the SHACL gate found, as they do for `/graph/push`. The count is of the payload, so
it's the same when a graph already held some of it.

Two Python-specific hazards are handled explicitly:

- **Background tasks are held in a set on app state.** `asyncio` keeps only a
  weak reference to a running task, so a task nobody holds can be collected
  mid-flight. The run would simply stop, leaving a `Running` message and no
  error to explain it.
- **`Conn` is frozen**, so capturing it for a background task is sound by
  construction. The Node bridge had to capture `req.conn` into a local before
  `setImmediate` because the request is not safe to touch once the response
  has gone out; here there is no request to go stale.

Ingest runs under the same validation gate as `/graph/push`, deliberately —
a second write path that skipped the gate would make arming it meaningless.

### The scheduler, and the bug that shaped it

A firing passes three gates — status, persona capability, ODRL daily cap —
and writes a provenance record **whichever way it goes**. Provenance is not a
success log: a rejected firing that leaves no trace is indistinguishable from
a scheduler that never ran.

Rate limits are counted from provenance rather than from memory, so a cap
survives a restart. The count only includes `committed` and `read-only`
outcomes: a firing refused by a gate must not consume the allowance that
refused it, or one rejection permanently costs a slot.

**Three things are structural rather than careful.**

*Every query names its graph.* A policy lookup written without a `GRAPH`
wrapper reads the default graph, matches nothing, reports "no limit", and
disables rate limiting entirely — with no error, and clean logs. Nothing about
that query is invalid; it just asks the wrong place. So every scheduler query
is built through `vocab.graph_query`, which refuses an empty graph, and there
is a test asserting no query escapes the store without a `GRAPH` clause. It is
a structural test because the failure had no behavioural signature.

*An unreadable policy fails closed.* "No policy declared" is unlimited; "a
policy is declared but will not resolve" raises `PolicyUnresolvable` and the
firing is rejected. Collapsing those two into a nullable return is what let a
broken query read as permission. A rate limiter that fails open is not a rate
limiter.

*Units come from the property name.* `sched:intervalMs` is milliseconds,
`sched:intervalSeconds` is seconds. Inferring the unit from magnitude would
silently reinterpret a legitimately long interval, and a scheduler firing a
thousand times more often than asked is a bad way to find out.

**Two connections, never one.** The scheduler reads its configuration through
the admin dataset and acts through the dataset a task names in
`sched:datasetScope`. Conflating them puts task output in the admin dataset.
Every `/scheduler/*` route is pinned to admin regardless of the caller's
`X-Dataset-Override`, and says so in the response — one scheduler per process
means one registry and one provenance trail, and a per-caller view of either
would be a fiction.

**The scheduler routes are admin-only, reads included.** A task runs with the
bridge's own authority, not its creator's, so letting anyone with the bearer
token create or fire one was a privilege escalation. A caller must resolve to a
Person holding the admin (or owner) role on the *admin dataset*. A request that
`X-Dataset-Override` points elsewhere is refused (`403
scheduler_requires_admin_dataset`) rather than quietly served, because the
caller's identity was resolved against that other dataset and says nothing
about this one. A missing identity is a 401; a non-admin is a 403
`admin_required`.

**Recursion has two guards.** A task already in flight is skipped rather than
recorded, which is the cross-tick half: a task whose action indirectly
triggers itself would otherwise queue firings faster than they retire until
the process dies. The within-firing half is that nothing in the execution path
calls `fire` again.

**Proposals are never written straight through.** An `LLMInvocation` returns
Turtle plus a one-line summary; the Turtle is validated, and anything that
fails is quarantined with its text intact so it can be inspected rather than
lost. With no proposer configured the outcome is `deferred`, not `committed` —
recording success for a firing that produced nothing would corrupt both the
provenance trail and the rate-limit count derived from it.

`since` on `/scheduler/activity` must carry a timezone. An unqualified
`xsd:dateTime` compares indeterminately against qualified stamps within ±14
hours, so a recent window returns nothing while a distant one works. The
bridge refuses the value rather than returning a misleading empty list.

**Live findings, not yet fixed.** Reading real provenance on a running
scheduler in August 2026 — rather than exercising it with test doubles — surfaced
three issues, none visible from the unit suite. No later change to the scheduler
addresses them:

- **Truncated proposals.** Every quarantined `LLMInvocation` firing traced back to
  the proposal being *truncated mid-statement*, not to malformed RDF from the
  persona. The quarantine design is what made this diagnosable at all — the raw
  text is kept rather than discarded on parse failure — but the reported error (a
  Turtle syntax error) points at the wrong culprit entirely.
- **No way to abstain.** A task whose preconditions can never be met — a scheduled
  invocation asking for a session summary with no session to summarise — can only
  quarantine or, once truncation is fixed, start committing placeholder writes.
  There's no first-class "nothing to do here" outcome.
- **Doubled provenance.** Records arrived in pairs roughly 0.4s apart on every
  firing, `lastFired` was never populated, and `triggerType` reported raw
  blank-node labels (`b0`..`b6`) instead of a resolved trigger type. The duplicate
  records matter beyond cosmetics: the ODRL daily cap is counted from provenance,
  so if one firing genuinely writes two records, every capped task is consuming
  its allowance twice as fast as configured.

### Projection hooks — proposed, not ported

Much of the bridge began as a port. This did not: the Node bridge had
`HB_PROJECTION_HOOK_ARCH` logged as a design, not built. So the shape here is
a proposal against a few stated constraints — graph authoritative, targets
subscribe, each configured separately, invoked through an output trigger
rather than built in natively — and the design decisions below can still
change, the `proj:` namespace in particular.

**The bridge never learns SQL.** A hook declares a scope (a CONSTRUCT, or a
registered named query), a target string it treats as opaque, and how the
target wants change expressed. It computes triples and hands them over. The
target does the transforming — which is what makes a second and third target
type tractable, and what keeps Postgres MCP's own maintained functionality
from being reinvented here.

**Retraction handling is the part people forget, so it is the design centre.**
Each hook keeps the last slice it successfully delivered in a watermark graph,
`urn:{dataset}:projection:{id}`. Additions are in the fresh slice and not the
watermark; retractions are the reverse. Both are computed server-side with
`FILTER NOT EXISTS`, so nothing passes through a local parser and Turtle 1.2
survives. It is the same delta machinery as the `Sync` rule write mode.

**The watermark only moves on a settled delivery.** That is the entire retry
story: a failed or unacknowledged delivery leaves it where it was, so the next
run re-derives exactly the same difference. Delivery is at-least-once, which
is why `keyPredicate` exists — a target that cannot tolerate a repeat should
key its writes.

For a `pull` hook the scratch graph survives until acknowledgement rather than
the delta being recomputed at ack time. The watermark then advances to exactly
what was handed over, even if the graph moved on in between. The cost is that
an abandoned pending delivery leaves a scratch graph behind, which is what
`/projection/sweep` reclaims — settling the delivery as failed and dropping
the graph. Sweeping is safe to run often and safe to run too eagerly: it never
touches the watermark, so a swept delivery's difference is simply offered
again on the next run. It also drops scratch graphs with no delivery behind
them at all, which is what a crash between creating the graph and recording
the delivery leaves. Schedule it with a `maintenance: projection-sweep` task.

**Change mode is per hook, never global**, because whether history is
preserved is a property of the target:

| Mode | Sends | For |
|---|---|---|
| `append` | additions only | append-only logs; retractions are meaningless |
| `upsert` | additions keyed, retractions as deletes | current-state tables |
| `soft-delete` | retractions as tombstones | targets that keep history |
| `replace` | the whole slice each time | targets that cannot do partial updates |

**Two delivery modes, and only one of them is code here.** `webhook` POSTs the
envelope. `pull` queues it for a target to collect and acknowledge — which is
how an MCP-based Postgres agent or an XSLT processor participates without the
bridge knowing anything about either.

**Who may operate hooks, and where they may send.** The projection routes used
to be gated by the bearer token alone, so a token holder could register a hook
with any scope and any endpoint and read the dataset out through it. Now:

- Every route needs a resolved identity.
- Registering, changing status, running, resetting, sweeping, acknowledging and
  rejecting need `holon:grantsWrite` on the dataset's hook registry graph
  (`urn:{dataset}:projections`). Deleting a hook needs the stricter
  `holon:grantsReplace`, as dropping a pipeline does. Listing hooks and
  deliveries needs an identity only.
- A hook's scope is read with the bridge's own authority, so the check that the
  *caller* may read it happens where they cause it to be read or see the
  result: on registration, on `run`, and when fetching a pending delivery's
  payload. A CONSTRUCT scope must pass the same graph-level check as an
  ad-hoc query (so `GRAPH ?g` is refused to non-admins); a named-query scope
  must be reachable from the caller's persona. Admins bypass.
- A `webhook` endpoint must pass the egress policy at registration **and**
  again at every send (the endpoint is data in the graph, and the allowlist can
  change after it was stored). The default is `https` only, no credentials in
  the URL, and every address the host resolves to must be public — loopback,
  private, link-local (including the cloud metadata address), CGNAT and
  reserved ranges are refused, as are hosts that do not resolve. Redirects are
  never followed. Set `WEBHOOK_ALLOWLIST` (comma-separated `host`, `host:port`
  or `*.suffix`) to restrict delivery to those hosts and nothing else; a listed
  host is exempt from the `https` and public-address rules, which is how a
  deployment points a hook at a service on its own network on purpose.
  **Upgrading:** hooks that deliver to plain-`http` or private targets stop
  working until those hosts are listed.
- The check resolves the host and the HTTP client resolves it again on
  connect, so a hostile DNS server could answer differently the second time
  (DNS rebinding). Not closed here; pinning the connection to the checked
  address would be the complete fix.

### `source_url` is an outbound request too

`POST /ingest` with a `source_url` (and the `ingest` MCP tool) makes the bridge
GET a URL the caller chose. The caller needs only write access to the target
graph, and an LLM driving the tool can be steered to a URL by a document it is
reading, so this is the same exposure as a webhook: the bridge sits next to
Fuseki, the cloud metadata service and whatever else listens on a private
address. The fetch therefore passes the webhook policy, on the URL **and on every
redirect hop**:

- Default: `https` only, no credentials in the URL, every resolved address
  public. Loopback, private, link-local (including `169.254.169.254`), CGNAT and
  reserved ranges are refused, as are hosts that do not resolve.
- `FETCH_ALLOWLIST` (same entry syntax as `WEBHOOK_ALLOWLIST`, a separate
  setting) restricts the fetch to those hosts and nothing else; a listed host is
  exempt from the `https` and public-address rules, which is how a deployment
  ingests from a service on its own network on purpose.
- Up to three redirects are followed, each one re-checked; a redirect to an
  internal address is refused before it is requested.
- The body is streamed and abandoned past `FETCH_MAX_BYTES` (default 10 MiB),
  counted after decompression, so neither a huge body nor a small one that
  expands can fill the bridge's memory.
- Errors say what kind of failure it was (`refused: ...`, `HTTP 404`, `timed
  out`, `request failed (ConnectError)`), not the client library's account of
  it, and never repeat credentials from the URL. Refusals are by policy, before
  any connection, so the fetch cannot be used to probe addresses outside the
  allowlist. (An allowlisted host *can* still be probed: an entry without a port
  allows any port, and the error kind distinguishes a refused connection from an
  HTTP answer. List ports where that matters.)

**Upgrading:** `source_url` values that use plain `http`, point at private
addresses, or carry `user:password@` in the URL stop working until the host is
listed in `FETCH_ALLOWLIST` (credentials in the URL are refused even then). The
DNS-rebinding limit above applies here too.

This also closes the two loose ends from the previous slices. A pipeline stage
with an `external` transformer that names a hook now executes instead of
deferring, and a scheduler task can name a hook as its action. Both stop at
the same boundary and now cross it the same way. A stage or task that names
*no* hook still defers — the honest outcome when there is genuinely nothing to
hand over.

### Triggers are edge-triggered, and re-arm on the falling edge

A named trigger's condition is a SELECT projecting `?focus`; each focus that
matches fires the trigger's rule once. "Once" is kept in a ledger graph
(`urn:{dataset}:trigger-log`). Previously the ledger was append-only, so a
focus that fired could never fire again, even after its condition went false
and came true a second time.

Each evaluation now compares the condition's current matches with the ledger.
A live firing whose focus no longer matches is stamped `hev:clearedAt` (the
firing is *superseded, not deleted* — the history stays); the next time that
focus matches it fires again. Details worth knowing:

- A condition that fails to evaluate clears nothing: an error is not a falling
  edge.
- Auto-executing triggers (`reviewRequired false`) re-arm the same way.
- With `reviewRequired` (the default) a new proposal is **not** stacked on a
  candidate that is still Pending for the same trigger and focus; the firing
  reports `skipped-pending-candidate` and the focus is picked up once the
  earlier candidate is resolved.
- A condition must not carry a `LIMIT`: a truncated result looks like a
  falling edge for the rows cut off and would clear them.
- The candidate's `hev:proposedFromFiring` now points at the firing that was
  actually recorded; the two IRIs used to be minted separately, so the link
  dangled.

### Registering a trigger, and why the checks happen then

A trigger is definer's rights in the strictest sense: once it exists the bridge
evaluates its condition and runs (or stages) its rule *as itself*, on a write
or a sweep, with nobody calling. So there is no caller to check at firing time,
and the checks happen at `POST /named-trigger` (MCP: `register_named_trigger`)
instead. The trigger names a **condition** (a registered named SELECT projecting
`?focus`) and an **action** (a registered named rule, bound with `$this` set to
each focus), and registering requires that the caller could do what the trigger
will do:

- `holon:grantsWrite` on the trigger registry (`urn:{dataset}:named-triggers`).
- Both the condition and the rule must exist and be reachable from the caller's
  persona. One the caller cannot reach is reported as unknown, as elsewhere, so
  a restricted tool never confirms its own existence. The condition must be a
  SELECT and the rule a CONSTRUCT.
- The caller must be able to *read* what the condition and the rule read (the
  same graph-level check as an ad-hoc query), since the trigger would otherwise
  read it as the bridge on their behalf. Admins bypass.
- A **reviewed** trigger (`review_required` true, the default) stages its
  output as a candidate, so the caller needs write access to the candidates
  graph; approving the candidate is its own gated write by the approver, and
  only ever merges.
- An **auto-executing** trigger (`review_required` false) writes with nobody
  reviewing it, so the caller needs write access to the rule's target graph,
  and replace access as well when the rule reconciles wholesale
  (`Replace`, `Sync`, `Supersede`).

Making a trigger Active again (`POST /named-trigger/{id}/status`) re-runs the
same checks, so a suspended auto-executing trigger cannot be switched back on by
someone who could not have registered it; suspending or deprecating needs only
the registry grant. Deleting needs replace on the registry. Overwriting a
trigger keeps its IRI, so its firing history carries over: change a trigger's
condition and a focus that fired under the old one is still treated as handled.

Manual evaluation (`POST /named-trigger/{id}/evaluate`) now runs only the
trigger asked for (it used to run every Active trigger of the same kind and
filter the answer) and needs the same write access a firing exercises.

Not covered: the list and get routes still do not narrow by persona.

### Triggers fire after every write, and re-check who armed them

**What fires them.** A state trigger used to be evaluated only after a fluent
transition, so a trigger over data written any other way sat idle until a fluent
happened to change. Every route that writes domain data now evaluates state
triggers once the write has committed: `push_turtle` / `/ingest` /
`create_holon` / `approve_candidate` (all through `write_turtle_to_graph`),
`POST /sparql/update`, `DELETE /graph`, `POST /graph-op`, running a named rule,
running a named update, and scheduler tasks that write (rule, pipeline,
payload, LLM proposal). The hook runs *after* the write lock is released, never
changes the write's outcome (a failure is logged and swallowed), and is not
recursive: writes made by a firing do not themselves fire state triggers. A rule
whose output should set off another trigger is picked up by that trigger's next
evaluation.

Not hooked, on purpose: the registries (named queries, rules, projections,
triggers, pipelines), the audit log, identity and delegation administration, the
message store, projection and scheduler bookkeeping, SHACL scratch graphs, and
snapshot restore. A write whose graphs are all bookkeeping graphs (registries,
trigger ledger, candidates, projection state, sequences, shapes) is skipped; if
the graphs are not known, triggers are evaluated.

**`watchedPredicate` now does something.** A trigger that declares watched
predicates is evaluated only when the write touched one of them. What a write
touched is derived conservatively: parsed from the Turtle, or from the
INSERT/DELETE templates of a SPARQL update. Anything that cannot be accounted
for completely, such as RDF 1.2 syntax, a variable or path predicate, a
`replace` (which also removes what was there), CLEAR/DROP/COPY/MOVE/ADD, or text
that does not parse, counts as "unknown", and nothing is narrowed. A trigger that
declares no watched predicates is always evaluated. Narrowing is therefore an
optimisation that can only cost a query, never a missed firing, provided the
trigger's declared predicates cover what its condition depends on.

**Who a firing answers to.** A trigger runs as the bridge, but it was accepted on
the strength of one person's access, recorded as `hev:armedBy` when it is
registered or re-activated. When it is about to fire, that person's access is
checked again with the registration checks (read access to the condition and
rule, and the write the trigger performs). If they can no longer do it, because
the grant was revoked, a delegation lapsed, or they were removed, the focus is
skipped with outcome `skipped-definer-unauthorised` and a warning is logged.
Nothing is written to the ledger for a skipped focus, so it fires normally if
access comes back. Notes:

- The check is only made when there is something to fire, and a verdict is reused
  for 30 seconds, so a revocation takes effect within that window.
- If the check itself fails (the store is unreachable), the focus is skipped for
  now and the failure is not cached.
- Toolset/persona reachability is not re-checked at firing: it depends on the
  person's current session persona, which a firing does not have. It remains a
  registration-time check.
- A trigger with no recorded definer (hand-authored Turtle) runs as before.
  Set `TRIGGERS_REQUIRE_DEFINER=true` to refuse to fire any trigger that cannot
  be traced to a person.
- Activating a trigger transfers it to the activator: whoever arms it answers for
  it.

### Agent endpoints: an outbound gateway with two human gates

The bridge does not run agents. It keeps a **registry** of places a task may be
sent (`hb:AgentEndpoint`, in `urn:{dataset}:agents`) and a **ledger** of every
task it did send (`hb:AgentCall`, in `urn:{dataset}:agent-calls`). Two people
stand around each call: one decides what *leaves*, one decides what *lands*.

```
request ──▶ PendingApproval ──approve──▶ Sending ──▶ Responded ──▶ candidate ──approve──▶ graph
                 │                          │
                 └──reject──▶ Rejected      └──▶ Failed ──retry──▶ Sending
```

- **What leaves.** Placing a call (`POST /agent-call`, MCP `request_agent_call`)
  records it with the *exact* JSON body that would be sent, including the result
  of any context query, and sends nothing. `GET /agent-call/{id}` shows that body;
  `POST /agent-call/{id}/approve` sends those bytes and no others (the body's
  digest is stored). Placing needs write access to the call ledger -- that grant
  is what "may use agents" means -- plus read access to everything the context
  query reads, and write access to the candidates graph and the target graph if
  an answer is asked for.
- **What lands.** An agent's reply is a 200 JSON object `{status, summary,
  turtle?}`. Anything else is a recorded failure. If it carries Turtle and the
  call named a target graph, the Turtle is **staged as a candidate** (the same
  queue triggers and pipelines use, provenance `hb:proposedByAgentCall`) and
  never written. Approving *that* is the ordinary ACL- and SHACL-gated merge.
- **At most once.** Approval moves the call to `Sending` under the dataset write
  lock *before* any bytes leave, and the HTTP call runs with the lock released.
  Two racing approvals send once. A crash mid-send leaves `Sending`, not a
  call that could go twice; `retry` resends it (immediately if `Failed`, after
  the endpoint's timeout plus 60 seconds if `Sending`). The call id travels as
  `Idempotency-Key`, so an agent that deduplicates recognises the retry.
- **Credentials by reference.** An endpoint stores `credentialRef: env:NAME`
  (and optionally `signingRef` for an HMAC over `timestamp.body`), never a
  secret. The secret is read from the environment only while sending, is never
  logged, stored or echoed, and an error names the reference, not the value.
  `NAME` must start with `AGENT_CREDENTIAL_PREFIX` (default `HB_AGENT_`), and an
  endpoint that carries a credential is refused unless its host is in
  `AGENT_ALLOWLIST`. Without those two rules, anyone who could register an
  endpoint could name `env:DATABASE_PASSWORD` and aim it at their own host.
- **Egress** is the webhook policy under a different setting: https, public
  addresses only, no credentials in the URL, redirects never followed (a
  redirect is a failure), response size capped, total deadline enforced. The
  endpoint is re-checked at every send, because it is data in the graph and the
  allowlist can change after it was stored. DNS rebinding is the same documented
  residual risk as for webhooks.

**Three ways to place a call**

| From | How | Who it is placed as | Approval |
|---|---|---|---|
| A person | `request_agent_call` | the caller | a person approves |
| A trigger | `on_fire_agent` on `POST /named-trigger` (instead of `on_fire`), with `agent_task`, optional `agent_context` (a named query bound to the focus) and `agent_target_graph` | whoever armed the trigger, re-checked at firing exactly as for a rule trigger | held for a person **unless both** the trigger's `reviewRequired` is `false` **and** the endpoint's `callReview` is `false` |
| A pipeline | a stage with `build:transformer "agent"`, `build:agentEndpoint`, `build:promptText` (the task) and optionally `build:agentContext` / `build:targetGraph` | whoever ran the pipeline | always a person; the stage ends `Deferred` with the call id |

A temporal trigger with an agent action is how a *schedule* places calls (the
`trigger-sweep` maintenance job evaluates it). A scheduled **pipeline** has no
person, so an agent stage in it fails with a message saying so rather than
placing a call as nobody.

A call queued by policy waits as `Approved`. Nothing is sent from inside the
write or sweep that caused it; the scheduler's `agent-dispatch` maintenance job
(a task with `maintenance="agent-dispatch"`), or `POST /agent-calls/dispatch`,
sends them, after re-checking that the requester may still place the call and
that the endpoint is still active. Without that job scheduled, policy-approved
calls simply wait. A trigger does not stack a second call for a focus while one
is still open.

Toolset/persona reachability is not applied to endpoints. Asynchronous agents
(a 202 and a later callback) are not supported: a reply is the response to the
request or it is a failure.

**Under the scheduler's gates.** The `agent-dispatch` job passes the same three
gates as any task, and the gates know it sends data to a third party:

- *Capability.* A persona needs the `AgentCall` action class to run it, whatever
  class the task declares (the declared class defaults to `ReadOnlyQuery`, which
  would otherwise let a read-only persona send). `POST /scheduler/task` refuses a
  dispatch task that does not declare `action_class` `AgentCall`.
- *Daily count.* The ODRL count bounds **calls sent**, not firings: a firing sends
  no more than what is left of the tightest task or persona limit (and at most 10
  per firing), records the number sent as `sched:units`, and the next firing sees
  it taken off. An idle firing costs nothing; calls the agent refused still count
  (a broken endpoint cannot be hammered past the limit); a firing that attempted
  nothing is `failed` and free. A manual run (`/scheduler/task/{id}/fire`) does not
  draw on the allowance, as for every task. Records written before units existed
  count as one each.

**In the audit graph.** Every step of a call's life is also written to
`urn:{dataset}:audit`, so `GET /audit` (admin-only) shows what left the dataset
without reading the ledger: `AGENT-CALL placed | approved | rejected | send |
result | dispatch refused | trigger refused`, each with the call (`hb:agentCall`),
the endpoint (`hb:agentEndpoint`), who acted, who authorised it, and the digest
and size of the body (never the body). The `send` entry is written after the
claim and **before any byte leaves, and the send does not happen if it cannot be
written**: the call fails unsent (`the audit log could not be written, so the call
was not sent`) and can be retried once the log is back. Other entries are
best-effort, as for every audit entry. A dataset whose audit level is `off` is
not asked for entries and so is not blocked by the log.

**A bounded queue.** `AGENT_MAX_OPEN_CALLS` (default 200, `0` = no limit) caps the
calls open to one endpoint (`PendingApproval`, `Approved` or `Sending`). Past it,
`POST /agent-call` answers **429** `too_many_open_calls`, and a trigger whose
condition matches more focus nodes than fit records `failed` for the rest rather
than filling the ledger.

### Three guards against runaway firing

They catch different shapes of the same problem, which is why there are three
rather than one.

**In flight.** A task still running is skipped, not queued. Without this a slow
task on a fast tick accumulates overlapping firings.

**Depth.** A firing reached from inside another firing carries a depth, and
past `SCHEDULER_MAX_FIRING_DEPTH` it is refused and recorded. Nothing in the
current action set nests, so this is installed ahead of the feature that needs
it rather than after the incident. State triggers have shipped since without
needing it, because a firing's own writes do not fire them; subscriptions would.

**Per pass.** Within one tick a task fires at most once at top level and cannot
be reached again through another task's action. This is the one the in-flight
check misses, and it was the gap worth closing: A triggering B triggering A
involves no task re-entering *itself*, so nothing is ever simultaneously in
flight and the cycle simply runs. Manual and top-level firings are never
blocked by it.

### Proposals: deferred, failed, and quarantined are three different things

An `LLMInvocation` task can end four ways, and collapsing any of them loses
information that matters:

| Outcome | Means |
|---|---|
| `deferred` | no proposer configured — nothing was attempted |
| `failed` | the proposer tried and errored — a rate limit, a bad key, a timeout |
| `quarantined` | something came back but did not validate, or no Turtle could be recovered from it |
| `committed` | validated and merged |

The first two were originally one branch, which meant a broken persona read as
a configuration choice. An unparseable reply is quarantined **with its raw
text**, because unreadable output is the most informative thing there is about
a misbehaving prompt.

The persona returns a one-line summary alongside its Turtle. The summary is
stripped before validation — left in the payload it is a parse error, and a
parse error there quarantines a proposal that was actually fine — and it ends
up in the provenance record, never in the graph.

Grounding does more for proposal quality than prompt wording: the proposer
shows the persona the SHACL shapes its output must satisfy and the predicates
already in use in the target graph. A persona shown nothing invents a
vocabulary and gets quarantined.

### Compare-and-set minting

The mint UPDATE fires only if the counter still holds the value that was
read, then reads back to confirm. Two concurrent minters cannot both claim
a number; the loser retries. Counters live in `urn:{dataset}:sequences`,
which is the same convention point as everything else.

### Literal escaping

Everything the bridge writes on a caller's behalf goes through
`turtle.escape_literal`. An unescaped quote or newline in generated Turtle
produces a write that fails quietly and keeps failing.

### One shared `.env`, loaded once, before anything reads it

`holonbridge` and `holonbridge_mcp` used to have the same silent gap:
neither actually called `load_dotenv()` anywhere. A `.env` sitting next to
either process did nothing at all — every setting came from whatever was
already in the real process environment, and `Copy-Item .env.example .env`
looked like a complete setup step while quietly being one.

`holonbridge/envfile.py` fixes this with one loader both processes call,
rather than two separate `.env` conventions to keep in sync. Discovery is
`HOLONBRIDGE_ENV_FILE` (an explicit path, for a launcher that doesn't run
from the project directory — Claude Desktop's config is exactly this case)
falling back to `.env` in the current working directory (what `cd` into the
project and just run either command gives you for free). A real environment
variable always wins over the file — `python-dotenv`'s own default — which
is what lets a one-off `$env:X = ...` override still work without editing
anything.

**It has to load before the first `os.getenv()` call, not merely before
`main()`.** `holonbridge_mcp/server.py` reads its constants — `BRIDGE_URL`,
`BEARER`, `ANTHROPIC_KEY` — at module level, which run the instant the
module is imported, including via a direct `python -m holonbridge_mcp.server`
that never goes through `__main__.py` at all. So the load call sits at the
top of that file, and at the top of `holonbridge/config.py`, rather than
inside `main()` where it would arrive one step too late for either entry
point's own settings. It's idempotent — a second call in the same process is
a no-op — so both files can call it unconditionally without coordinating who
goes first.

**An explicit path that doesn't resolve fails loudly.** Silently falling
back to CWD discovery when `HOLONBRIDGE_ENV_FILE` is set but wrong just
relocates a typo into a confusing "why isn't my token set" several steps
downstream. A missing `.env` in the *implicit* case is fine and says
nothing — plenty of setups supply real environment variables directly and
have no file at all — but an explicit path is a promise, and a broken one
should say so immediately.

### Auditing a `.env` without exposing it

`python scripts/env_audit.py --env /path/to/.env` lists every variable the file
defines with a description, and says which ones the code still reads. It reads
names only: no value, and nothing derived from one (not even whether it is
empty), is stored or printed, and a test runs it over a file of sentinel secrets
to hold it to that. Run it where the real `.env` lives and share the report, not
the file. `--format json` and `--out FILE` are there for pasting or diffing.

The report has five parts: defined and read (current); used only by scripts;
orphan candidates (defined, referenced nowhere in the repository); read by the
code but not defined (the default applies); and documented in `.env.example` but
not read. "Orphan" is a candidate, not a verdict. The tool sees this repository
only, so a variable used by Fuseki, ngrok or a launcher looks orphaned here, and
`env:NAME` credentials registered on agent endpoints live in the graph (the
`HB_AGENT_` family is treated as current for that reason). Descriptions come from
`.env.example`, then from the comment beside the code that reads the variable;
one marked † is a nearby comment that may describe a group.

Each name is also tagged with where its value would come from: `generated` (a
secret you can create yourself, like a bridge token or signing key), `external`
(has to come from outside: a provider's API key or OAuth credentials, a path, a
URL, a login or host name, the name of a dataset that exists), `setting` (a
choice with a default: a TTL, a mode, a switch) or `unknown`. These are guesses
from the name and from how the code parses the value; the JSON report carries the
reason for each, and a bare `*_KEY` is left `unknown` on purpose because a
provider's key and a signing key you generate look the same.

### Credentials: one token, one role, and claiming a dataset

A token to the REST bridge is exactly one of three kinds, and the bridge refuses
to start if one string is configured as two of them:

| Kind | Configured as | What presenting it means |
|---|---|---|
| legacy | `BEARER_TOKEN` | Shared secret. The caller names any identity in the `x-holon-animus-id` header, so the header proves nothing. |
| identity | `IDENTITY_TOKENS=token=name,…` | The token *is* that identity; a header naming anyone else is a 403. |
| proxy | `PROXY_TOKENS=token,…` | A trusted proxy (the MCP remote, after OAuth) that has verified the caller and asserts the identity in the header. |

Startup also refuses `ALLOW_LEGACY_BEARER=false` when no identity or proxy token
is configured, since no credential could then authenticate. Identity and proxy
tokens must be at least 24 characters.

The MCP is a proxy, so it cannot present the `BEARER_TOKEN`. It reads its own
token from `HOLONBRIDGE_MCP_TOKEN`, and falls back to `BEARER_TOKEN` only when
that is unset or blank — an existing single-token setup is unchanged. A blank
`BEARER_TOKEN=` in the shared `.env` (the REST side, once it has moved to
proxy/identity tokens) does not hide the MCP's own token.
Remember that a real environment variable beats the file: a machine-level
`BEARER_TOKEN` outranks a blank one in `.env`, so delete it from the
environment instead. With no token at all the MCP sends no `Authorization`
header, which is correct for an open loopback bridge and otherwise a 401
`missing bearer token`; it logs which variable it used (never the value) at
startup, or a warning when there is none.

**Claiming a dataset.** A dataset that exists in Fuseki but has no owner or
admin answers every gated route with 401, because there is no Person who could
authorise anything. `holonbridge-bootstrap-admin` is the operator-side way in;
`DATASET_CLAIMANTS` is the in-band one. It is a comma-separated list of
identifiers; empty (the default) turns the in-band claim off.

- A caller may `POST /admin/dataset/initialise` (MCP tool `initialise_dataset`)
  only if its identity is *established* — an identity token, or a proxy
  asserting one — **and** is on the list. The legacy token and an open
  deployment never qualify. The caller becomes the owner; nothing names anyone
  else.
- Such a caller who calls a gated route on an open dataset gets a typed
  `401 dataset_unclaimed` with the remedy. It is a prompt to ask the person, not
  permission. Anyone else gets the plain 401, so this cannot be used to ask
  which datasets are open.
- Refusals: **403** for an ineligible caller (the same whether or not the
  dataset is open); **404 `unknown_dataset`** when the server does not host the
  dataset (checked after eligibility, so it does not reveal which datasets
  exist; create it first -- see below); **409 `dataset_already_claimed`** when it
  already has an owner or admin. The 409 is audited as a refusal, with its
  reason, so it survives the `denials` audit level. If Fuseki's
  `/$/datasets` admin API is unavailable the 404 check is skipped rather than
  guessed.

**Creating a dataset.** `POST /datasets` (MCP tool `create_dataset`) creates a
new, empty dataset through Fuseki's admin API. It is create-only: the bridge has
no way to drop a dataset, so removing one stays a deliberate step in Fuseki.

- Body: `name` (1-64 characters, lower-case letters, digits, `-`, `_`, starting
  with a letter), `kind` (**required**: `persistent` is TDB2 and survives a
  restart; `memory` loses its contents when Fuseki restarts), and `claim`
  (default true: the caller becomes the owner, so nobody can take the dataset in
  the gap; false creates it and writes nothing, for instance to set up bank
  scoping first), and `shapes` (default true: seed the bundled identity,
  delegation and fluent shapes into the new dataset's shapes graph).
- **SHACL needs a Fuseki restart.** Fuseki's admin API can only create a dataset
  from a fixed template (it no longer accepts an uploaded configuration, which
  could read any file on the server), and the template has no `/shacl` endpoint.
  A SHACL-gated bridge cannot write to such a dataset. So when
  `FUSEKI_CONFIG_DIR` is set, the bridge appends a `shacl` endpoint to the
  configuration file Fuseki wrote for the new dataset
  (`{FUSEKI_CONFIG_DIR}/{name}.ttl`), leaving everything else in it as Fuseki
  wrote it, and the response says `restartRequired: true`. **Restart Fuseki**
  and the endpoint exists. The restart cannot be avoided (Fuseki reads service
  configuration only at startup), so when creating several datasets, create them
  all and restart once (`restart_fuseki` can do it, see below). The response's `shaclEnabled` is read back from
  Fuseki, so it stays `false` until then. Without `FUSEKI_CONFIG_DIR` the
  dataset is still created, and `shaclConfigError` says why it has no endpoint.
  The bundled shapes are seeded at once, so they are in place when it does.
- **In-memory datasets after a Fuseki restart.** Checked live: the dataset comes
  back with its `shacl` endpoint but **empty** — the seeded shapes and the owner
  are gone, and a SHACL-gated bridge then rejects every write to it (400, "shapes
  graph is empty or absent"). `POST /admin/dataset/shapes` (MCP tool
  `seed_dataset_shapes`) puts the bundled shapes back into the active dataset,
  and with `claim: true` makes the caller its owner again, in one call. It only
  fills an **empty** shapes graph (existing shapes are never overwritten, and
  that is reported rather than treated as an error), and it has the same gate as
  creation, `DATASET_CREATORS`. The create response for a `memory` dataset says
  all of this.
- **Snapshot and restore.** `POST /admin/dataset/snapshot` (MCP `snapshot_dataset`)
  saves every graph of the active dataset to `SNAPSHOT_DIR/{dataset}/{id}/` — a
  `manifest.json` and one Turtle file per graph, the id being the UTC time — and
  `POST /admin/dataset/restore` (`restore_dataset`) puts a snapshot back into an
  **empty** dataset, ownership and data included. The newest `SNAPSHOT_KEEP`
  (default 5) are kept, older ones removed only after a new one is safely written;
  `GET /admin/dataset/snapshots` (`list_snapshots`) lists them, and `restore_dataset`
  takes an optional `snapshot` id (default: the newest), so a good earlier state is
  still there after a bad write. It works on a **persistent** dataset too, as a
  bridge-side copy, though restore still only fills an empty one. Take the snapshot
  **before** restarting Fuseki: it is a checkpoint, not a backup system, and it
  reads the whole dataset through the bridge's memory. Rules: snapshot needs **admin on the dataset** (it reads
  everything in it); restore uses the `DATASET_CREATORS` gate, because an empty
  dataset has no admin, and **never overwrites** (a dataset with content is refused);
  an empty dataset is never snapshotted; listing uses the restore gate; the audit graph is not counted as content and is merged, not
  replaced, on restore; a snapshot over `SNAPSHOT_MAX_BYTES` (default 50 MB) is
  refused; graphs are stored and restored as text, never parsed, so RDF 1.2 passes
  through. Off unless `SNAPSHOT_DIR` is set (the directory is created on the first
  snapshot; a trailing `/` or `\` makes no difference, and forward slashes are the
  safe choice on Windows). Checked live: a `memory` dataset snapshotted, Fuseki
  restarted, then restored with its owner, shapes and data intact.
- **Export as one zipped TriG file.** A snapshot is a checkpoint on the bridge's own
  disk for a restore into the same host, and nothing returns it, so it is lost with
  the host. `POST /admin/dataset/export` (MCP `export_dataset`) writes the whole active
  dataset as `SNAPSHOT_DIR/{dataset}/exports/{id}.trig.zip`: one TriG file (every named
  graph as a `GRAPH <iri> { ... }` block, and the default graph, if it has triples, as
  `{ ... }`) plus a `manifest.json` with a sha256 and per-graph counts. Any triple store
  can load it. Graphs are fetched as N-Triples and wrapped as text, never parsed, so RDF
  1.2 triple terms pass through; blank-node labels are prefixed per graph (`_:g0002_b0`)
  so two graphs that both contain `_:b0` stay different nodes, by a tokeniser that never
  touches text inside an IRI or a string literal. The zip is streamed to a temporary file
  and moved into place when complete; memory is the largest single graph. `EXPORT_MAX_BYTES`
  (default 200 MB, uncompressed) is checked as it is written, so a refused export leaves
  nothing behind. Needs **admin on the dataset** (the file holds identity, delegation and
  audit graphs too); an empty dataset, or one holding only its audit graph, is never
  exported. Retention is the newest `SNAPSHOT_KEEP` plus, if `SNAPSHOT_MAX_AGE_DAYS` is set,
  nothing older than that (also applied to snapshots), except that the **newest is always
  kept**; pruning happens only after the new file is in place. `GET /admin/dataset/exports`
  (`list_exports`) lists them, metadata only.
  **Getting it off the host:** with `EXPORT_SIGNING_KEY` set (32+ characters), the export
  response carries an expiring link (`downloadPath`, plus `downloadUrl` when
  `EXPORT_PUBLIC_BASE_URL` is set), and `POST /admin/dataset/export/{id}/link`
  (`export_download_link`) makes a fresh one for an earlier export. `EXPORT_LINK_TTL` is
  the default life (900 s; 60 to 86400 per request). A link is an HMAC over dataset, export
  id and expiry, names one file, and needs no bearer token, so `curl` from another machine
  fetches it; anyone holding a live link can download the export, so treat it like the
  export. Every bad link (signature, expiry, names, links off) is the same 403, and a
  refused link is not audited because the dataset in the URL is the caller's until the
  signature checks out. Exports, link-making and valid downloads are always audited.
  Without a key the file is still written and stays on the host. Not built yet: restoring
  from an export (use a snapshot for that), a scheduled export, and pushing the file off
  the host on its own.
- **Restarting Fuseki from the bridge.** `POST /admin/backend/restart` (MCP
  `restart_fuseki`) returns a plan by default and restarts only with `commit: true`.
  It refuses while an in-memory dataset holds data with no snapshot or pinned backup
  to rebuild it from, unless you accept the loss, and it rebuilds the others afterwards. `POST
  /admin/dataset/pin-default` (`pin_default_backup`) keeps one snapshot out of the
  rotation for that purpose. The gate is `FUSEKI_RESTARTERS`, and the host needs the
  helper in [deploy/fuseki-restart](deploy/fuseki-restart/README.md).
- Gate: `DATASET_CREATORS`, a comma-separated list, empty by default (which
  turns creation off). Same standard as claiming — an identity token, or a
  proxy asserting an identity, that is on the list; never the legacy token or an
  open deployment — but a **separate list**, because creating a dataset
  allocates storage (and, for `memory`, heap) on a Fuseki every dataset shares,
  which admin on one dataset cannot imply. Being a claimant or an admin is not
  enough.
- Refusals: **403** for an ineligible caller; **400** `bad_dataset_name` /
  `reserved_dataset_name` (`admin` and the scheduler dataset); **409**
  `dataset_exists` (compared case-insensitively, since Windows folds case) or
  `dataset_limit_reached` (`MAX_DATASETS`, default 50, counted from what Fuseki
  reports); **502** `admin_api_unavailable` or `create_failed`. A successful
  creation is always audited, like initialising a dataset, whatever the audit
  level.
- Fuseki's default rule admits `/$/` admin requests only from the same machine,
  so this works as shipped when the bridge and Fuseki share a host. A remote
  Fuseki needs its admin API opened to the bridge, and note the bridge sends its
  bank token as a Bearer header, which Fuseki's default Shiro setup does not
  read.
- **Bank scoping order matters.** A new dataset uses `urn:{dataset}:{role}`
  unless it is already in the bank's `bankScopedDatasets`. To have
  `urn:{bank}:{dataset}:{role}`, add it to `config.json` and reload *before*
  creating it (or create with `claim=false` and do so before its first write);
  identity written under one convention is orphaned when the setting changes.
  The response reports `bankScoped` and the graph IRIs.

---

### Working stores: a private copy, and only the changes go back

With `WORKING_STORE_DIR` set, each administrator gets a small on-disk pyoxigraph store inside
the bridge, one per MCP instance. Copy graphs into it, change them, compare, push. Fuseki stays
the authority.

- **What a store is keyed by:** the signed-in login and `X-Holon-Instance`, which the MCP server
  sends from `HOLONBRIDGE_INSTANCE`. Not the Person IRI, which differs between datasets, because
  one store can hold graphs from several datasets and join them in one query.
- **A push sends only the triples that changed**, in one update, after checking under the
  dataset's write lock that the original still equals the copy's base. A whole-graph replace
  would be simpler and would be wrong twice: it could overwrite a writer that does not take that
  lock, and Oxigraph normalises numbers and dates, so it would rewrite literals nobody touched.
- **The usual gates apply**, against the graph the push would leave behind: `check_write`, the
  structural freeze, SHACL (whenever the dataset has shapes), the audit log, triggers. Event,
  fluent and scene graphs can be copied but not pushed; use `update_fluent`.
- **An existing blank node cannot be changed by a push.** SPARQL has no name for it. New
  blank-node structures, RDF 1.2 annotations included, are fine.
- **Access is checked on every use.** Lose admin on a dataset and the copies from it disappear.
- **`SERVICE` and `LOAD` are refused.** Oxigraph would run them from inside the bridge process.
  It needs no space after a keyword, so a prefix whose name contains `service` (or `load`, in an
  update) is refused too: rename the prefix. In strings, IRIs, comments and variables the words
  are fine.
- **The size is exact and seldom counted.** Oxigraph finds the size of a store by scanning it, so
  the bridge counts once after a store opens and then keeps the figure up to date. An update made
  only of `INSERT DATA`, or only of `DELETE DATA`, costs a lookup for each triple it names. Any
  other update is followed by one scan. `WORKING_STORE_MAX_TOTAL` is checked before an update
  runs, so a single update can go past it.
- **Every call is timed in the log** at INFO: `working-store op=update result=ok pool_ms=0.1
  lock_ms=0.0 work_ms=0.4 triples=512 rows=-`. A high `lock_ms` or `pool_ms` is a queue; a high
  `work_ms` is a slow operation. No SPARQL, graph names, triples or owner. `triples=-` means
  the store has not been counted since it opened.
- **Not backed up.** The stores are outside Fuseki's nightly backup, and one process at a time
  can open them.

A query that is already running cannot be cancelled, so past `REQUEST_TIMEOUT` the caller gets a
504 and that one store stays busy until it finishes.

## MCP layer

`holonbridge_mcp` speaks to the REST API over HTTP like any other client, so
there is one authorisation path and one validation path rather than two that
drift.

It has 153 tools, grouped by file in `holonbridge_mcp/tools/`:

- **Session and identity:** banks, datasets, identity, delegation, focus
- **Data:** SPARQL, graphs and holons, SHACL, fluents, events, the holon catalog,
  lifecycle, portals, DataBooks, media, sequences, the working store
- **Stored definitions:** named queries, named projections, named rules,
  pipelines and ingest
- **Automation:** the scheduler, triggers, candidates, agent calls, projection hooks
- **Operations:** the audit log, and the Fuseki restart
- **Natural language:** `nl_query`

The scheduler tools always target the admin dataset, whatever dataset the
session is otherwise using.

For Claude Desktop or Claude Code (on Linux and macOS the command is
`/path/to/holon-bridge-python/.venv/bin/python`):

```json
{
  "mcpServers": {
    "holonbridge-py": {
      "command": "C:\\path\\to\\holon-bridge-python\\.venv\\Scripts\\python.exe",
      "args": ["-m", "holonbridge_mcp.server"],
      "env": {
        "HOLONBRIDGE_ENV_FILE": "C:\\path\\to\\holon-bridge-python\\.env"
      }
    }
  }
}
```

Claude Desktop does not launch from the project directory, so the implicit
`.env`-in-CWD discovery that works from a shell doesn't apply here —
`HOLONBRIDGE_ENV_FILE` is the one line that points it at the same shared
file `holonbridge` itself uses, instead of duplicating the token,
`HOLONBRIDGE_URL`, and everything else into this block by hand. The older
shape still works if you'd rather keep this config self-contained:

```json
      "env": {
        "HOLONBRIDGE_URL": "http://localhost:3031",
        "HOLONBRIDGE_MCP_TOKEN": "<your-token>",
        "HOLONBRIDGE_DATASET": "bridgerton",
        "ANTHROPIC_API_KEY": "sk-ant-..."
      }
```

Anything set directly in this block still wins over the shared file — a
launcher's own `env` is real environment, and real environment always beats
`.env`.

`HOLONBRIDGE_DATASET` sets `X-Dataset-Override` on every call, so a second
MCP entry pointed at a different dataset needs no second bridge process.

**Over stdio, the token is what says who you are.** The process has no sign-in, so
it sends no identity of its own. Use a token listed in `IDENTITY_TOKENS`, as in
"Install and run". With a plain `BEARER_TOKEN`, the tools whose routes need a
known caller answer 401.

### Remote transport, for claude.ai

stdio only works where the client can launch a child process — Claude Desktop
and Claude Code. claude.ai connects from Anthropic's servers, not from your
machine, so it needs a URL:

```bash
python -m holonbridge_mcp --transport both --port 3032
ngrok http --url=your-subdomain.ngrok.io 3032
```

| `--transport` | Serves |
|---|---|
| `http` (or `streamable-http`) | Streamable HTTP at `/mcp` |
| `sse` | The older HTTP+SSE transport at `/sse`, deprecated in the MCP spec |
| `both` | Both, so that connectors can move to `/mcp` one at a time |

Then add the ngrok URL plus `/mcp` as a custom connector. How it signs in depends
on which credential you configure:

- **GitHub OAuth** (next section) tells callers apart, which most routes need.
- **`MCP_INBOUND_TOKEN`**, a shared secret of at least 24 characters, sent as an
  `Authorization: Bearer` request header. It names nobody, so everyone who holds it
  acts as whoever the MCP's own bridge token is bound to, if it is bound to anyone.

`/mcp` runs stateless, so each request carries its own identity. The checks of the
transports on Linux, two people signed in at once included, are still to be
recorded in [#50](https://github.com/kurtcagle/holon-bridge-python/issues/50).

**The remote transport refuses to start with no credential configured,** and
that is the point. stdio needs no authentication because only the process that
launched it can talk to it. A tunnelled endpoint is reachable by anyone who
finds the URL, and this server *holds* the bridge's bearer token — so an
unauthenticated caller inherits `sparql_update` and `push_turtle` without ever
seeing a credential. The bridge's own token protects `:3031`; it does nothing
for `:3032`.

The gate is raw ASGI middleware rather than Starlette's `BaseHTTPMiddleware`,
which buffers responses and would quietly turn the SSE stream into a single
blob.

**The MCP SDK's own DNS-rebinding protection has to be told about the
tunnel.** It defaults to on with an empty `allowed_hosts`, meaning localhost
only — correct for a server reached directly on 127.0.0.1, and exactly wrong
behind ngrok, which forwards with the public hostname in `Host`. The symptom
is a `421 Misdirected Request` and a `ValueError: Request validation failed`
raised from inside the SSE handler, *after* the whole OAuth flow has already
succeeded — which makes it read as an auth failure when authentication was
never the problem. The allowlist is derived from `MCP_PUBLIC_URL`, which the
OAuth layer already requires, so there's nothing extra to configure for the
ordinary case; `MCP_ALLOWED_HOSTS` (comma-separated) covers a second tunnel,
a reverse proxy, or a custom domain. Protection stays enabled either way —
this widens the allowlist, it does not switch the check off, and a `Host` not
on the list still gets 421.

Three ports now, and only one of them should ever be public:

| Port | What | Exposed |
|---|---|---|
| 3030 | Fuseki | never |
| 3031 | HolonBridge REST | only if you want direct HTTP clients |
| 3032 | MCP remote transport | via a tunnel or proxy, for claude.ai |

### GitHub OAuth, as a second credential kind

`MCP_INBOUND_TOKEN` is one shared secret — anyone holding it has full access,
and every request looks the same in provenance. Setting
`GITHUB_OAUTH_CLIENT_ID` adds a second, additive credential kind: a
GitHub-identified session token, so a caller is an allowlisted login rather
than an anonymous holder of a string. Both can be configured at once; neither
is required to enable the other.

```powershell
$env:GITHUB_OAUTH_CLIENT_ID     = "<from a GitHub OAuth App>"
$env:GITHUB_OAUTH_CLIENT_SECRET = "<from the same App>"
$env:MCP_PUBLIC_URL             = "https://your-subdomain.ngrok.io"
$env:MCP_JWT_SECRET             = [Convert]::ToBase64String(
  [Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
$env:MCP_ALLOWED_GITHUB_LOGINS  = "<your-github-login>"

python -m holonbridge_mcp --transport both --port 3032
```

The MCP server also needs a bridge token listed in `PROXY_TOKENS`, set as its own
`HOLONBRIDGE_MCP_TOKEN`: only a proxy token, or the shared `BEARER_TOKEN`, may
pass on who the caller is.

Register the OAuth App at github.com/settings/developers first — Homepage
URL is whatever you like, **Authorization callback URL must be
`<MCP_PUBLIC_URL>/callback/github`** exactly, since that is the only redirect
GitHub will accept back from this flow.

**Two OAuth flows are layered here, not one.** Claude's MCP client speaks
ordinary authorization-code-with-PKCE OAuth to this server, preceded by
Dynamic Client Registration (RFC 7591) — that is flow 1, and this server is
its authorization server. `/authorize` bridges into a second, ordinary OAuth
exchange with GitHub, used purely to answer "which human is this" — that is
flow 2, and it is invisible to the MCP client, which only ever sees flow 1
complete. Getting this distinction wrong is exactly where the earlier Node
implementation spent most of its debugging time (dynamic client registration
arriving unhandled, `code` vs `access_token` confusion in the redirect,
well-known routes landing behind the auth gate) — this port implements the
full shape from the start rather than the "static token dispenser that
speaks OAuth's vocabulary" the Node side started from.

**Scope is identity-only.** `read:user` is all that is requested, and
GitHub's own access token is discarded the moment `login` has been read — it
is never stored, logged, or held past that one call. This server does
nothing on a user's behalf on GitHub; it only asks who they are.

**`MCP_ALLOWED_GITHUB_LOGINS` is required, with no permissive default.** An
OAuth layer that establishes identity but authorizes anyone with a GitHub
account is a worse default than the single shared token it's meant to
improve on — so setting `GITHUB_OAUTH_CLIENT_ID` with an empty or absent
allowlist refuses to start, the same way an unset `MCP_INBOUND_TOKEN` always
has. Comma-separated, case-insensitive.

**Only S256 PKCE is accepted.** `plain` is legal per spec for constrained
clients but weaker, and every MCP client encountered so far uses S256, so
there is no compatibility reason to accept it. `/authorize` rejects anything
else before it ever reaches GitHub.

**Session tokens are stateless JWTs**, signed with `MCP_JWT_SECRET`,
`sub`=GitHub login, default 12h lifetime (`MCP_JWT_TTL_SECONDS`). Verification
is signature and expiry only — a login removed from the allowlist mid-session
is not re-checked until its token expires, which trades a short TTL for not
needing a lookup on every request. `/token` also issues a **refresh token**
(`MCP_REFRESH_TTL_SECONDS`, default 30 days, renewed at each use): opaque,
stored only as a SHA-256 hash, rotated on every use, and a replayed one revokes
its whole family. The allowlist is re-checked at every refresh, so a removed
login stops working within one `MCP_JWT_TTL_SECONDS`, which can therefore be
kept short. Set `MCP_DATA_DIR` so client registrations and refresh tokens
survive a restart (SQLite, single host); unset, they live in memory and a
restart forces re-registration and re-authorisation.

**The well-known/register/authorize/token endpoints are reachable with no
credential at all**, deliberately — an OAuth authorization server that
requires a token to reach `/authorize` cannot issue its first one. This is
the one place `BearerGate`'s open-path list is more than an afterthought:
during development, the first version of this made those paths bypass auth
by returning the *health-check's own canned response* instead of forwarding
to the real handler — passable-looking but wrong every time, since the
handlers never ran at all. Fixed, and there's a test
(`test_oauth_metadata_is_reachable_with_no_credential_at_all`) guarding
specifically against that shape of regression, not just against the 401.

**They also have to be open when GitHub OAuth is *not* configured at
all — not just when it is.** A real claude.ai connector, static-token-only,
no GitHub OAuth vars set, hit every one of these paths and got 401 across
the board, before it ever tried the working `MCP_INBOUND_TOKEN` it had
already been given. The client speaks the MCP Authorization spec and probes
OAuth discovery unconditionally, ahead of any credential it already holds;
a 401 on a discovery endpoint reads as "authenticate to find out how to
authenticate," which stalls a client that never needed OAuth in the first
place. Fixed: these paths are exempt from the gate regardless of whether
GitHub OAuth is configured. Unconfigured, there's genuinely no route behind
them, so exempting them just lets the request fall through to the transport
Mount's own 404 — the correct "not supported here" signal, and nothing
about that response is sensitive to reveal.

**`/.well-known/oauth-protected-resource` also has to be served at a
path suffixed with the resource's own — `/sse` here — not only the bare
path.** RFC 9728 §3.1 allows this; the same live connector trace showed it's
not optional in practice; it specifically requested
`/.well-known/oauth-protected-resource/sse` and nothing at the bare path
would have answered that even once GitHub OAuth was configured, since the
route for the suffixed variant didn't exist at all. Same handler, same
content, both paths — the suffix is only where the client looked, not a
different resource description. `/mcp` is registered too, for
`streamable-http`.

`nl_query` samples the store's classes and predicates first, so the model
writes against terms that actually exist, and always returns the generated
query alongside the results for inspection.

---

## Banks

A bank is a named connection to a backend: a server, a default dataset and
optional credentials. (It used to be called a profile.) Banks live in
`~/.holonbridge/config.json`, or wherever `HOLONBRIDGE_CONFIG` points. See
`examples/config.json`. A `local` bank is always synthesised from the
environment, so the bridge starts cleanly with no config file present.

---

## Tests

```
python -m pytest -q
```

By default the backend is stubbed at the `FusekiClient` boundary, so the suite
exercises auth, override handling, endpoint guards, the delta gate, holon projection,
registry loading, both binding strategies, all four rule write modes,
topological ordering, ingest, message persistence, every scheduler gate, and
the projection watermark — without a live Fuseki. The GitHub OAuth layer adds
its own suite on top, with GitHub's two endpoints monkeypatched at the only
two points this codebase ever calls out to them — PKCE, the allowlist,
one-time codes, JWT verification, and the composed app's routing (open OAuth
paths, gated transport path, both credential kinds), and the shared `.env`
loader (both discovery paths, real-environment precedence, the loud failure
on a bad explicit path), and the transport-security allowlist (the tunnel
hostname derived from MCP_PUBLIC_URL, extra hosts declared explicitly, and
localhost-only when no public URL is set). Dataset listing has its own
suite against a stubbed Fuseki admin response, including the typo case — a
switch to a nonexistent dataset must fail loudly rather than silently
emptying. The write-mode-aware SHACL fix has structural tests asserting
*which graph gets copied*, since in a stubbed world the replace-as-merge bug
has no behavioural signature — the stub replays scripted reports rather
than running SHACL, so only the `COPY` call itself distinguishes correct
from incorrect.

The run on `main` at `d6003bf` (January 1, 2027) gave 3,319 passed and 397
skipped. It's worth being direct about what that number does and doesn't mean:
none of the SHACL bugs above, nor the scheduler findings, were caught by the stubbed tests.
Every one of them surfaced from running the bridge against real data.

That is why some tests now run against a real store. They are among the skipped
ones unless you point them at one:

| Variable | Runs |
|---|---|
| `HOLONBRIDGE_TEST_FUSEKI_HOME`, or `HOLONBRIDGE_TEST_JENA_URL` | the Jena tests (`tests/jena_support.py`) |
| `HOLONBRIDGE_TEST_FUSEKI_URL` | the as-of reads (`tests/test_get_holon_asof_live.py`) |
| `HOLONBRIDGE_TEST_FLUREE_BIN` | the Fluree tests (`tests/fluree_support.py`) |

---

## Known issues

The [issue tracker](https://github.com/kurtcagle/holon-bridge-python/issues) is
the current list. As of January 1, 2027:

| What | Severity |
|---|---|
| [#50](https://github.com/kurtcagle/holon-bridge-python/issues/50): the checks of the MCP transports on Linux are not recorded as done | Verification gap |
| [#60](https://github.com/kurtcagle/holon-bridge-python/issues/60): a SHACL constraint that spans named graphs cannot be enforced, and a shapes graph containing one is refused | Missing feature |
| Scheduler LLM proposals truncate mid-statement, quarantining as a misleading Turtle syntax error | Medium — misdiagnosable, not data-lossy |
| A scheduled task with unmeetable preconditions has no way to abstain | Design gap |
| Scheduler: duplicate provenance per firing, `lastFired` never populated, `triggerType` leaks blank-node labels | Medium — affects ODRL cap accuracy |

The three scheduler findings have no issue of their own here. "The scheduler, and
the bug that shaped it" above has the detail.

## Next slices

In the order that yields the most per unit of work:

1. A first real target, to test the projection hook contract against something
   that pushes back. A Postgres subscriber on `pull` would exercise `upsert` and
   `keyPredicate` properly, and the RDF-to-SQL mapping question — no standard
   direction, unlike R2RML the other way — is easier to answer with one concrete
   target in hand than in the abstract.
2. The three scheduler findings, and then a live proposal. The parsing and
   quarantine paths are well exercised by now, by a real if unintended two-day
   production failure.
3. `sched:Subscription`, over state triggers. The recursion guards it was waiting
   on are in place, including the per-pass cycle check, but they want proving
   against a real subscription before being trusted.
