---
id: https://w3id.org/databook/holon-bridge-python-evidence-routing
title: "Evidence Is Not a Command: Routing Evidence and Commands in HolonBridge"
type: databook
version: 1.0.0
created: 2026-12-03
updated: 2026-12-03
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
  accepted evidence. Records the settled decisions, what the first pull request
  enforces (fluent state is diverted at approval), a gap analysis against the
  current code, and the remaining work items.
status: step-1-implemented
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

Reading of rule 3, to be confirmed: the evidence does not touch the fluent. Once it is in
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

`approve_candidate` now partitions the candidate's Turtle (`holonbridge/evidence.py`).

- Triples that are not fluent state are merged exactly as before, through the same
  ACL- and SHACL-gated write.
- Fluent-state triples are **diverted, not dropped, and the candidate is not rejected**.
  They are kept on the candidate's own record as `hev:DivertedClaim` nodes, so a person can
  see them and issue a command if they agree.
- The claims are written in the same SPARQL update as the decision, so a decision and its
  claims are both there or neither is.
- A candidate with no fluent state is merged byte for byte as before and records nothing.
- A candidate that is *entirely* fluent state merges nothing, makes no write call, and is
  still decided.
- Turtle that does not parse is passed through, so the write path gives its ordinary error.

Worked example. A candidate holds:

```turtle
ex:warehouse a ex:Site ; ex:label "North" .
ex:fluent-stock holon:currentValue 99 .
```

Approval merges the first line. The second is recorded on the candidate:

```turtle
<urn:ds:candidates:c1> hev:divertedFluentTriples 1 ;
    hev:divertedClaim <urn:ds:candidates:c1:claim:4065a0ae73616a4e> .
<urn:ds:candidates:c1:claim:4065a0ae73616a4e> a hev:DivertedClaim ;
    hev:claimSubject <urn:ex:fluent-stock> ;
    hev:claimPredicate <https://w3id.org/holon/currentValue> ;
    hev:claimObjectText "\"99\"^^<http://www.w3.org/2001/XMLSchema#integer>" ;
    hev:divertedBecause "fluent state: written by a command, not by approved evidence" .
```

Plain IRIs are stored as links; literals and blank nodes are stored as N3 text, so no
stored term can be read back as live data. The claim IRI is a hash of the triple under the
candidate's IRI, so recording the same claim twice is one node. At most 200 claims are
recorded per candidate; the total is always recorded in `hev:divertedFluentTriples`. The
approval response reports `divertedFluentTriples` and a capped `diverted` list.

## 5. Gap analysis against the code

| Path | What it does today | Status |
|---|---|---|
| `POST /candidate/{id}/approve` | Merges the candidate | **Done**: fluent state diverted |
| `POST /pipeline/{id}/propose-candidate`, trigger and agent staging | The only ways to stage a candidate | No general evidence-submission route |
| `/ingest` (packets) | Writes the payload with `write_turtle_to_graph`; the receipt goes to the inbox graph | **Open**: any triple the caller holds a graph grant for lands |
| `push_turtle`, graph routes | Same write path | **Open**, as above |
| `POST /fluent/update`, `/fluent/update-many` | The command pathway in effect | No envelope declaring it a command |
| Trigger fluent action (`hev:onFireFluentQuery`) | Applies rows through `update_fluents` as the definer | **Exists**, dataset-wide only; holon-scoped triggers do not run fluent actions yet |

Until the open rows are closed, step 1 is a correctness guard on the evidence pathway, not
a security boundary: a caller with a graph grant can still write fluent triples directly.

## 6. Work items

1. **Divert fluent state on approval.** Implemented in this pull request.
2. **Envelope header** declaring a submission as evidence or command, and a general
   evidence-submission route. Evidence routes to a candidate, a command to the fluent path.
3. **Trigger fluent actions in holons and holon portals**, so "evidence, then trigger, then
   fluent" works inside a catalogued holon and not only dataset-wide.
4. **Derived assertions cite their evidence.** A fluent assertion produced by a trigger
   should name the candidate it came from. Not yet checked: whether the ledger already has
   a field for this.
5. **Mixed packets** (evidence and command in one): split or refuse. Preferred: the packet
   declares its kind up front, and a mixed packet is refused.

## 7. For Kurt to confirm

- **Divert or reject.** A candidate carrying fluent state is partly merged, with the rest
  kept as claims. The alternative is to reject the whole candidate. Diverting keeps the
  evidence usable; rejecting is stricter and simpler to reason about.
- **The trigger exception** as read in section 1.
- **Item 5**, refuse versus split.

## 8. Limits and what was not verified

- Tested against the in-memory rdflib store, not a live Fuseki. That the decision and its
  claims are one atomic update on Jena is assumed, not observed.
- A candidate staged before this change and approved after it is partitioned like any other.
- Blank nodes are not preserved as nodes in a claim; they are recorded as text.
