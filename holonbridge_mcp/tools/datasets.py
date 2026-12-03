"""Dataset listing and override tools.

Both tools here read or write the calling identity's own dataset override
via ``session.current_dataset_override()`` / ``session.set_dataset_override()``
-- never the raw ``session._dataset_overrides`` dict directly -- so this
module imports ``session`` itself (qualified access), not just
``mcp``/``_call``. See ``session.py``'s own docstring for why a plain name
import would go stale, and for the 2026-09-23 change from one override per
process to one per caller identity.

CHANGED 2026-09-27: added ``provision_text_index``. Thin wrapper over
``POST /datasets/{name}/text-index`` -- all the actual patch logic lives
server-side in ``provisioning.py``; this module just forwards the call.
Admin-gated on the bridge side, same as ``act_as``.

CHANGED 2026-10-27: added ``create_dataset``. Create only -- there is no drop
tool, deliberately. Gated server-side by ``DATASET_CREATORS``, not by admin on
any one dataset.

CHANGED 2026-10-27: added ``seed_dataset_shapes``, for a dataset that came back
empty (an in-memory one after a Fuseki restart). Same gate as ``create_dataset``.
Also ``snapshot_dataset`` / ``restore_dataset``: checkpoint a dataset's graphs to
files before a restart and put them back after.

CHANGED 2026-11-07: added ``export_dataset`` / ``list_exports`` / ``export_download_link``:
the whole dataset as one zipped TriG file, fetchable on a link that expires. Unlike a
snapshot it is portable, and unlike a snapshot it can leave the bridge's host.
"""

from __future__ import annotations

from .. import session
from ..session import mcp, _call


@mcp.tool()
async def list_datasets() -> dict:
    """List the datasets the backend actually hosts.

    Different question from ``list_banks``, which reports the bridge's
    configured banks. A bank names a dataset it expects; this says what is
    really there. ``active`` marks the one *your own* calls are currently
    going to -- since 2026-09-23 this is your own dataset override, not a
    single value every caller through this process shares; a colleague
    calling this at the same moment can correctly see a different
    ``active`` if they've switched to a different dataset themselves.
    """
    result = await _call("GET", "/datasets")
    if isinstance(result, dict) and not result.get("error"):
        result["active"] = session.current_dataset_override() or result.get("active")
        result["datasetOverrideSource"] = session.current_dataset_override_source()
    return result


@mcp.tool()
async def switch_dataset(name: str) -> dict:
    """Point every subsequent call *you* make at a different dataset.

    Validates first: switching to a name the server does not host would
    otherwise produce empty reads that look exactly like empty data, which is
    a slow way to find a typo. Sets ``X-Dataset-Override`` on every following
    request you make, so it needs no restart and no second bridge process.

    Scoped to your own identity, not to this process as a whole -- since
    2026-09-23, a colleague reaching the same running holonbridge-mcp
    process under their own identity is completely unaffected by this call,
    and this call is unaffected by theirs. Before that change this override
    was a single value shared by every caller through the same process,
    which meant one person's switch silently moved the ground under
    everyone else's very next call.

    Persisted to disk under your own identity, not held only in memory — a
    process restart restores your choice instead of silently falling back
    to whatever ``HOLONBRIDGE_DATASET`` (or nothing) says, which is exactly
    the failure that motivated this. An explicit ``HOLONBRIDGE_DATASET`` env
    var still wins over any persisted value, for every identity alike, on
    the *next* restart, the same as every other setting in this codebase —
    persistence is a convenience for the ordinary case, not a way to
    override a deliberate operator-level pin.

    Pass an empty string to clear your own override and fall back to the
    active bank's own dataset. Clearing also removes your persisted file, so
    a restart after clearing starts genuinely fresh rather than restoring
    the just-cleared value.
    """
    if not name.strip():
        session.set_dataset_override("", "none")
        endpoint = await _call("GET", "/endpoint")
        return {
            "ok": True,
            "cleared": True,
            "dataset": endpoint.get("dataset") if isinstance(endpoint, dict) else None,
            "note": "override cleared; using the active bank's dataset",
        }

    check = await _call("GET", f"/datasets/{name.strip()}")
    if isinstance(check, dict) and check.get("error"):
        return {
            "ok": False,
            "requested": name,
            "detail": check.get("detail"),
            "note": "dataset not switched",
        }

    session.set_dataset_override(name.strip(), "explicit")
    return {
        "ok": True,
        "dataset": name.strip(),
        "graphs": check.get("graphs") if isinstance(check, dict) else None,
    }


@mcp.tool()
async def provision_text_index(
    dataset: str,
    extra_predicates: list[dict] | None = None,
    lucene_dir: str | None = None,
    commit: bool = False,
) -> dict:
    """Preview or apply a Lucene full-text index patch to a dataset's Fuseki
    assembler file.

    Admin-only on the bridge side (same gate as ``act_as``). Defaults to a
    dry run (``commit=false``) that returns the full proposed file content
    without writing anything -- read it over, then call again with
    ``commit=true`` once it looks right. Idempotent: re-running this against
    an already-provisioned dataset reports ``changed: false`` rather than
    adding a second index. Always requires a Fuseki restart to take effect;
    this tool never restarts Fuseki itself.

    Default indexed fields are the standard label/description vocabulary --
    rdfs:label, rdfs:comment, skos:prefLabel/altLabel/definition/comment,
    dcterms:title, sh:name, sh:description. ``extra_predicates`` adds fields
    specific to this dataset's own schema, each as
    ``{"field": "...", "prefix": "...", "local": "..."}``, e.g.
    ``{"field": "noteText", "prefix": "chloe", "local": "noteText"}``.

    Requires ``FUSEKI_CONFIG_DIR`` to be set on the bridge process -- this
    only works when the bridge and Fuseki share a filesystem.
    """
    return await _call(
        "POST",
        f"/datasets/{dataset}/text-index",
        json_body={
            "extra_predicates": extra_predicates,
            "lucene_dir": lucene_dir,
            "commit": commit,
        },
    )


@mcp.tool()
async def create_dataset(
    name: str, kind: str, claim: bool = True, shapes: bool = True, restart: str = "plan"
) -> dict:
    """Create a new, empty dataset on the backend. There is no drop tool.

    ``kind`` is required and is either ``persistent`` (a TDB2 dataset on disk,
    survives a Fuseki restart) or ``memory`` (in-memory: the contents are lost
    when Fuseki restarts). Ask the person which they want rather than guessing,
    and confirm the name with them too: the bridge cannot remove a dataset once
    it exists, so a mistake is theirs to clean up in Fuseki by hand.

    ``name``: 1-64 characters, lower-case letters, digits, hyphen or underscore,
    starting with a letter.

    Allowed only for a caller whose identity is established AND listed in the
    operator's ``DATASET_CREATORS`` -- anyone else gets a 403, and that is the
    same answer whatever the name. Being admin on some dataset is not enough.

    By default the caller becomes the new dataset's owner (``claim=true``), so
    nobody else can take it in the gap. Pass ``claim=false`` to create it without
    writing anything -- for instance to add it to the bank's ``bankScopedDatasets``
    first, so its graphs use the ``urn:{bank}:{dataset}:{role}`` convention from
    the very first write. The result reports ``bankScoped`` and the graph IRIs
    the dataset will use.

    Fuseki cannot create a dataset with a SHACL endpoint through its API, so
    the bridge adds one to the dataset's configuration file, and it only
    exists after Fuseki is RESTARTED (``restartRequired`` in the result;
    ``shaclEnabled`` is true once it is live). Until then a SHACL-gated bridge
    cannot write to the dataset. Unless ``shapes=false``, the bundled
    identity/delegation/fluent shapes are seeded into the shapes graph at once.
    Pass ``shapes=false`` too when you want a completely untouched dataset.

    When a restart is needed the result carries a ``restart`` block: the dry-run
    plan from ``restart_fuseki`` (datasets, kinds, backup sources, blockers),
    ``canRestart``, and what to do next. ``restart="commit"`` also performs the
    restart in the same call -- only for a caller on the operator's
    ``FUSEKI_RESTARTERS`` (checked BEFORE the dataset is created; otherwise 403
    and nothing is made). If something blocks the restart the dataset is still
    created and ``restarted`` is false. The default, ``"plan"``, never restarts.

    Does not switch you to the new dataset; call ``switch_dataset`` for that.
    """
    return await _call(
        "POST",
        "/datasets",
        json_body={"name": name, "kind": kind, "claim": claim, "shapes": shapes, "restart": restart},
    )


@mcp.tool()
async def seed_dataset_shapes(claim: bool = False) -> dict:
    """Put the bundled shapes back into the ACTIVE dataset, if its shapes graph is empty.

    For a dataset that came back empty: an in-memory dataset after a Fuseki
    restart keeps its name and shacl endpoint but loses its shapes and its
    owner, and a SHACL-gated bridge then rejects every write to it (400,
    "shapes graph is empty or absent") with no way to push the shapes through
    the gated routes. This restores them.

    ``claim=true`` also makes you the owner if the dataset has none, so one call
    restores both. It never overwrites: a shapes graph with any content is left
    alone (``seeded: false`` and why), and a dataset that already has an owner
    reports ``claimError`` rather than changing hands.

    Same gate as ``create_dataset``: only a caller whose identity is established
    and listed in the operator's ``DATASET_CREATORS``; anyone else gets a 403.
    Acts on the active dataset -- ``switch_dataset`` first.
    """
    return await _call("POST", "/admin/dataset/shapes", json_body={"claim": claim})


@mcp.tool()
async def snapshot_dataset() -> dict:
    """Save the ACTIVE dataset's graphs to files on the bridge's host. Do this BEFORE restarting Fuseki.

    An in-memory dataset comes back from a Fuseki restart empty. A snapshot lets
    ``restore_dataset`` put everything back as it was, shapes, ownership and
    data included. It is a checkpoint, not a backup system: it only helps if it
    is taken before the restart, and anything that must not be lost belongs in
    a persistent dataset.

    Needs admin on the dataset. Adds a timestamped snapshot and keeps the newest
    few (the operator's ``SNAPSHOT_KEEP``, default 5), so an earlier good state
    is still there after a bad write. Works on a persistent dataset too, as a
    bridge-side copy -- though restore only fills an EMPTY dataset. Refuses an
    empty dataset, and one larger than the operator's ``SNAPSHOT_MAX_BYTES``.
    Off unless the operator set ``SNAPSHOT_DIR``.
    Acts on the active dataset -- ``switch_dataset`` first.
    """
    return await _call("POST", "/admin/dataset/snapshot", json_body={})


@mcp.tool()
async def restore_dataset(snapshot: str | None = None) -> dict:
    """Put a snapshot of the ACTIVE dataset back into it. Use after Fuseki lost it.

    ``snapshot`` is an id from ``list_snapshots``; leave it out for the newest, or
    pass ``"default"`` for the pinned default backup (``pin_default_backup``).

    Only fills an EMPTY dataset and never overwrites: a dataset with any content
    is refused. Restores exactly what ``snapshot_dataset`` saved, ownership
    included, so the ownership comes from the snapshot, not from the caller.
    Same gate as ``create_dataset`` (``DATASET_CREATORS``), because an empty
    dataset has no admin to ask. If no snapshot exists, ``seed_dataset_shapes``
    can at least restore the shapes. Acts on the active dataset.
    """
    return await _call("POST", "/admin/dataset/restore", json_body={"snapshot": snapshot})


@mcp.tool()
async def list_snapshots() -> dict:
    """List the ACTIVE dataset's snapshots, newest first (id, time, who, size).

    Use the id with ``restore_dataset`` to restore an older one than the
    newest. Same gate as ``restore_dataset`` (``DATASET_CREATORS``). Shows
    metadata only, never contents.
    """
    return await _call("GET", "/admin/dataset/snapshots")


@mcp.tool()
async def export_dataset(
    link_ttl_seconds: int | None = None, holon: str | None = None
) -> dict:
    """Write the ACTIVE dataset as ONE zipped TriG file you can fetch and keep somewhere else.

    A snapshot (``snapshot_dataset``) is a checkpoint on the bridge's own disk, for a
    restore into the same host; nothing returns it, so it is lost with the host. An export
    is portable: ``{id}.trig.zip`` holds every graph as a TriG ``GRAPH`` block (and the
    default graph, if it has triples) plus a ``manifest.json`` with a sha256, and any triple
    store can load it. Blank nodes are kept distinct per graph. Graphs pass through as text,
    so RDF 1.2 triple terms are not parsed or lost.

    The response carries an expiring download link when the operator has set
    ``EXPORT_SIGNING_KEY`` (``downloadPath``, plus ``downloadUrl`` if
    ``EXPORT_PUBLIC_BASE_URL`` is set); without it, ``linkError`` says so and the file stays on
    the host under ``SNAPSHOT_DIR/{dataset}/exports/``. ``link_ttl_seconds`` shortens or
    lengthens the link (60 to 86400; default 15 minutes). Anyone holding a live link can
    download the export, which contains identity, delegation and audit graphs, so treat the
    link and the file as secret.

    Needs admin on the dataset. Keeps the newest ``SNAPSHOT_KEEP`` exports and drops any older
    than the operator's ``SNAPSHOT_MAX_AGE_DAYS`` (never the newest). Refuses an empty
    dataset, and one over ``EXPORT_MAX_BYTES``. Off unless the operator set ``SNAPSHOT_DIR``.
    Acts on the active dataset -- ``switch_dataset`` first.

    ``holon`` (IRI or slug of a catalogued holon) exports only the graphs that holon owns,
    in every role, with its slug, graphs and references in the manifest; not its
    references, and not the default graph. Retention is counted separately for holon exports
    and whole-dataset exports. There is no import for it yet.
    """
    body: dict = {}
    if link_ttl_seconds is not None:
        body["linkTtlSeconds"] = link_ttl_seconds
    if holon is not None:
        body["holon"] = holon
    return await _call("POST", "/admin/dataset/export", json_body=body)


@mcp.tool()
async def list_exports() -> dict:
    """List the ACTIVE dataset's exports, newest first (id, time, who, size, sha256).

    Use an id with ``export_download_link`` to get a fresh link to an earlier export.
    Needs admin on the dataset. Metadata only, never contents; ``linksEnabled`` says whether
    the operator has turned download links on.
    """
    return await _call("GET", "/admin/dataset/exports")


@mcp.tool()
async def export_download_link(export_id: str, ttl_seconds: int | None = None) -> dict:
    """Make a fresh expiring download link for an existing export of the ACTIVE dataset.

    ``export_id`` is from ``list_exports`` or ``export_dataset``. ``ttl_seconds`` is 60 to
    86400 (default: the operator's ``EXPORT_LINK_TTL``, 15 minutes). The link names one file
    and needs no token, so whoever holds it can fetch the export until it expires: share it
    accordingly. Needs admin on the dataset, and every link made is audited. 503 when the
    operator has not set ``EXPORT_SIGNING_KEY``.
    """
    body: dict = {}
    if ttl_seconds is not None:
        body["ttlSeconds"] = ttl_seconds
    return await _call("POST", f"/admin/dataset/export/{export_id}/link", json_body=body)


@mcp.tool()
async def pin_default_backup(snapshot: str | None = None) -> dict:
    """Pin a snapshot of the ACTIVE dataset as its DEFAULT BACKUP.

    The default backup is a copy kept apart from the rotating snapshots, so retention
    never removes it. ``restart_fuseki`` rebuilds an in-memory dataset from it in
    preference to the newest snapshot, and ``restore_dataset(snapshot="default")`` reads
    it. ``snapshot`` is an id from ``list_snapshots``; leave it out for the newest. Replaces
    the previous default. Take a snapshot first (``snapshot_dataset``).

    Needs admin on the dataset. Off unless the operator set ``SNAPSHOT_DIR``.
    Acts on the active dataset -- ``switch_dataset`` first.
    """
    return await _call("POST", "/admin/dataset/pin-default", json_body={"snapshot": snapshot})
