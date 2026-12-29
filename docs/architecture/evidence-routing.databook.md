---
id: https://w3id.org/databook/holon-bridge-python-evidence-routing
title: "Evidence Is Not a Command: Routing Evidence and Commands in HolonBridge"
type: databook
version: 1.2.0
created: 2026-12-03
updated: 2026-12-29
author:
  - name: Kurt Cagle
    iri: https://holongraph.com/people/kurt-cagle
    role: orchestrator
  - name: Claude Sonnet 5.5
    role: transformer
description: >
  Design note and implementation status for separating two kinds of submission.
  Evidence is staged as a candidate, and on approval becomes part of the working
  knowledge graph; it never changes a fluent directly. A command goes through its
  own pathway and may update fluents. The one exception is a trigger that acts on
  accepted evidence. Records the settled decisions, what is enforced today
  (approval refuses a candidate that carries fluent state), a gap analysis against
  the current code, and the remaining work items.
status: step-1-implemented-refuse
subject:
  - evidence
  - commands
  - fluents
  - candidates
  - named triggers
---

# Evidence Is Not a Command

## 1. The decision

Settled by Kurt Cagle on 2026-12-03:

1. **Evidence pathway.** Evidence is submitted, and stored as a candidate until it is
   approved. On approval it becomes part of the working knowledge graph. Evidence is a
   claim about the world, with provenance. It has no direct effect on a fluent.
2. **Command pathway.** Commands are submitted separately, with envelope headers that say
   they are commands. A command can update fluents.
3. **The exception.** Accepted evidence that becomes part of a trigger may change fluent
   values, though this should be exceptional.

Reading of rule 3, confirmed 2026-12-03: the evidence does not touch the fluent. Once it is in
the working graph, a **trigger** whose condition matches it may carry a fluent action, and
that action is a command issued by the trigger under its definer's authority, through the
ordinary fluent path. The evidence is the cause; the trigger is the author of the change.

## 2. Why fluent state is special

A fluent update is not just a write. It passes through operation modes, portals and their
locks, compare-and-set against the current assertion, and the ledger chain
(`hevt:supersedes`, `hevt:invalidatedAt`) that makes the history auditable. A candidate that
carried the triples a fluent update writes would change a fluent without any of that.

So the rule is structural, not advisory: approving evidence **never writes fluent state**.

## 3. What counts as fluent state

| Kind | Test |
|---|---|
| Scene state | any triple with predicate `holon:currentValue` or `holon:currentAssertion` |
| Ledger links | any triple with predicate `hevt:forFluent`, `hevt:supersedes` or `hevt:invalidatedAt` |
| A ledger entry | every triple whose subject is a `hevt:StateAssertion` or carries `hevt:forFluent` |

Declaring a fluent (`holon:fluentProperty`, its holder, its operation mode) is modelling,
not state, and passes through unchanged.

## 4. What step 1 implements

`approve_candidate` checks the candidate's Turtle (`holonbridge/evidence.py`) before it does
anything else.

- A candidate with **no fluent state** is merged exactly as before, through the same ACL-
  and SHACL-gated write.
- A candidate with **any fluent state is refused whole**: `422 fluent_state_in_evidence`,
  nothing merged, nothing written, the candidate stays Pending. The response gives the
  total and the first 20 offending triples. The reviewer can reject the candidate, or have
  evidence proposed again without the fluent state.
- It is refused, not partly merged, so what a reviewer approves is what lands. Kurt chose
  this on 2026-12-03; the first version (PR #127) diverted the fluent part into
  `hev:DivertedClaim` nodes and merged the rest, and that machinery has been removed.
- A candidate that **cannot be read is refused**: `422 evidence_unreadable`, and it stays
  Pending. Until 2026-12-29 it was passed on to the write path, which was wrong: rdflib reads
  only RDF 1.1, so a candidate using RDF 1.2 went unchecked.
- The text is read by an RDF 1.2 parser (pyoxigraph, now a dependency), and IRIs are compared
  as Jena resolves them.
- A fluent value that is only **quoted** in a triple term
  (`ex:claim rdf:reifies <<( ex:stock holon:currentValue 99 )>>`) is a record of a claim, not
  state, and is let through. Stating it as well, with `{| ... |}` or `~`, is refused.
  `REFUSE_QUOTED_STATE` in `evidence.py` changes this.
- A candidate that is already decided is reported as decided (409), not as carrying fluent
  state.

Worked example. A candidate holds:

```turtle
ex:warehouse a ex:Site ; ex:label "North" .
ex:fluent-stock holon:currentValue 99 .
```

Approval is refused, and the whole candidate stays Pending:

```json
{"detail": {"error": "fluent_state_in_evidence", "total": 1,
  "triples": [{"s": "<urn:ex:fluent-stock>",
               "p": "<https://w3id.org/holon/currentValue>",
               "o": "\"99\"^^<http://www.w3.org/2001/XMLSchema#integer>"}]}}
```

To change the stock level, issue a command (`POST /fluent/update`). To record the site,
propose the first line alone.

## 5. Gap analysis against the code

| Path | What it does today | Status |
|---|---|---|
| `POST /candidate/{id}/approve` | Merges the candidate | **Done**: refused if it carries fluent state |
| `POST /pipeline/{id}/propose-candidate`, trigger and agent staging | The only ways to stage a candidate | No general evidence-submission route |
| `/ingest` (packets) | Writes the payload with `write_turtle_to_graph`; the receipt goes to the inbox graph | **Open**: any triple the caller holds a graph grant for lands |
| `push_turtle`, graph routes | Same write path | **Open**, as above |
| `POST /fluent/update`, `/fluent/update-many` | The command pathway in effect | No envelope declaring it a command |
| Trigger fluent action (`hev:onFireFluentQuery`) | Applies rows through `update_fluents` as the definer | **Exists**, dataset-wide only; holon-scoped triggers do not run fluent actions yet |

Until the open rows are closed, step 1 is a correctness guard on the evidence pathway, not
a security boundary: a caller with a graph grant can still write fluent triples directly.

## 6. Work items

1. **Refuse fluent state on approval.** Done.
2. **Envelope header** declaring a submission as evidence or command, and a general
   evidence-submission route. Evidence routes to a candidate, a command to the fluent path.
3. **Trigger fluent actions in holons and holon portals**, so "evidence, then trigger, then
   fluent" works inside a catalogued holon and not only dataset-wide.
4. **Derived assertions cite their evidence.** A fluent assertion produced by a trigger
   should name the candidate it came from. Not yet checked: whether the ledger already has
   a field for this.
5. **Mixed packets** (evidence and command in one) are **refused**. The packet declares its
   kind up front in the envelope; it is not split.

## 7. Decisions

Settled by Kurt Cagle on 2026-12-03:

- The trigger exception, as read in section 1.
- A candidate carrying fluent state is **refused whole**, not diverted.
- A mixed packet is **refused**, not split.

Open:

- **Where to refuse.** Today only at approval, so a bad candidate waits for a reviewer to
  find out. Refusing at staging (`propose_pipeline_candidate` and the trigger and agent
  stagers) would give the proposer the error at once. Approval would keep the check as a
  backstop for candidates staged before the change.

## 8. Limits and what was not verified

- Approval is tested against the in-memory rdflib store. What the check reads is compared with
  what Jena stores in `tests/test_evidence_jena.py`, run on Fuseki 6.2.0. A refusal writes
  nothing, so there is no multi-operation update to be atomic on Jena.
- Refused although Jena would take it: a triple term holding a string in triple quotes, which
  pyoxigraph 0.5.14 does not read. Write the string in single quotes with `\n`.
- A candidate staged before this change and approved after it is checked like any other.
- Pending candidates that already carry fluent state, if any exist in a live dataset, will
  now be refused on approval. Nothing here scans for them.
