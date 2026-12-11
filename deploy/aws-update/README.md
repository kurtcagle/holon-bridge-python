# Updating holon-bridge-python on AWS

Two files:

| File | Runs where | Does what |
|---|---|---|
| `update-holonbridge.sh` | on the instance | fetch, install, restart, health-check, and roll back automatically if the new version is unhealthy |
| `deploy_aws.py` | your machine | ships the updater to the instance (SSM or SSH), shows what would change, asks, applies |

The updater is shipped each time, so it never has to be installed or kept current on the host.

## Quick start

```bash
pip install boto3                      # SSM mode only
export HB_AWS_INSTANCE_ID=i-0123456789abcdef0
export AWS_REGION=us-east-2            # the default

python deploy_aws.py --ref main        # check, show the diff, ask, apply
python deploy_aws.py --check-only      # look only
python deploy_aws.py --rollback        # back to the revision before the last update
python deploy_aws.py --ssh ubuntu@mcp.holonbridge.dev --ref main     # SSH instead of SSM
```

Useful flags: `--ref <branch|tag|sha>`, `--run-tests`, `--stash`, `--force`, `--allow-downgrade`,
`--no-restart`, `--yes`, `--dry-run`, and `--env KEY=VALUE` to pass a setting to the updater
(for example `--env BRIDGE_UNIT=holonbridge.service`).

## What the updater does, in order

1. Takes a lock (one update at a time) and logs to `<install>/.git/holonbridge-update/update.log`.
2. Fetches, resolves the ref, and prints the incoming commits, the diffstat, and whether
   dependencies or `.env.example` changed. `--check` stops here.
3. Refuses if tracked files have local edits (`--stash` sets them aside), if the target is older
   than what is running (`--allow-downgrade`), or if the branch has diverged.
4. Backs up `.env` and `pip freeze`, records the current revision as "previous".
5. Checks out the target, runs `pip install -c constraints.txt -e ".[mcp,shacl,dev]"`, and imports
   `holonbridge.server` and `holonbridge_mcp.server` as a smoke test. Optionally runs the tests.
6. Restarts the REST bridge, waits for `GET /health` to say `"ok": true`; then restarts the MCP
   layer and waits for `/mcp` to answer with any HTTP status below 500.
7. Waits a few seconds, then confirms both units are still active (catches crash loops).
8. If any step from 5 on fails, it puts the previous revision back automatically. A failure before
   the restart step leaves the running services untouched.

It never touches Fuseki, Fluree, `.env`, datasets, snapshots or the restart helper. The public
URL (`MCP_PUBLIC_URL`) is checked afterwards but only warns: the proxy or tunnel is not something
an update changes, so it does not trigger a rollback.

After a rollback the log says so, `history.log` records it, and the exit code is non-zero.
`--rollback` can also be run by hand; run twice, it flips forward again.

## Assumptions to confirm on the host

* The checkout is `/opt/holon-bridge-python`. The venv is the one the units actually run: the
  updater reads it from each unit's `ExecStart`, and otherwise tries `.venv` in the checkout and
  then `/opt/holon-venv`. It stops before changing anything if that venv has no `pip`. Override
  with `--env VENV=...`, and the checkout with `--env INSTALL_DIR=...`.
* The units are `holonbridge.service` (REST, port 3031) and `holonbridge-mcp.service` (MCP, port
  3032). A unit that does not exist is skipped with a warning, so a single-unit setup also works.
  Check with `systemctl list-units 'holon*'`. Ports come from `HOLONBRIDGE_PORT` and `MCP_PORT` in `.env`.
* The MCP unit runs `holonbridge-mcp --transport http` (or `both`), so `/mcp` exists. If it runs
  stdio only (Claude launches it as a child process), there is no MCP unit to update: the updater
  skips a unit that does not exist, with a warning.
* **SSM**: the instance has the SSM agent running and an instance profile with
  `AmazonSSMManagedInstanceCore`; your own AWS identity may call `ssm:SendCommand` and
  `ssm:GetCommandInvocation`. SSM runs as root; the updater runs git and pip as the checkout's
  owner (`runuser`) and calls `systemctl` directly.
* **SSH**: the login user owns the checkout and has passwordless `sudo` for `systemctl`.

## Limits

* SSM returns at most 24,000 characters of output. The full log is always on the host.
* Local edits stashed with `--stash` stay in the stash; the updater does not re-apply them.
* A change that needs a one-off migration (for example new graphs or datasets) is not run by the
  updater. Check the commit list it prints, and `docs/whats-new.databook.md`, before applying.
* The bridge's own `restart_fuseki` helper (`deploy/fuseki-restart`) is separate and unaffected.
