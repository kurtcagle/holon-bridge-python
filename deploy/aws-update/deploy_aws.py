#!/usr/bin/env python3
"""Update holon-bridge-python on the AWS instance, from your own machine.

Ships ``update-holonbridge.sh`` (the file next to this one) to the instance and
runs it there, so the updater itself never has to be installed or kept current
on the host. Two transports:

* **SSM** (default): AWS Systems Manager Run Command. No SSH key, no open port 22;
  needs ``boto3``, AWS credentials, and the SSM agent plus the
  ``AmazonSSMManagedInstanceCore`` policy on the instance's role.
* **SSH**: ``--ssh user@host``. Needs only the system ``ssh``.

The default flow is: run the updater with ``--check`` (nothing changes), show
what would be deployed, ask, then apply. ``--yes`` skips the question.

Examples
--------
    python deploy_aws.py --instance-id i-0abc123 --ref main
    python deploy_aws.py --instance-id i-0abc123 --ref v3.1.0 --run-tests
    python deploy_aws.py --instance-id i-0abc123 --check-only
    python deploy_aws.py --instance-id i-0abc123 --rollback
    python deploy_aws.py --ssh ubuntu@mcp.holonbridge.dev --ref main

Only the standard library is needed for ``--ssh`` and ``--dry-run``.
"""
from __future__ import annotations

import argparse
import base64
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).with_name("update-holonbridge.sh")
DEFAULT_REGION = "us-east-2"          # the holonbridge instance and its S3 bucket live here
NOTHING_TO_DO = "nothing to do"       # what the updater prints when already current
IN_FLIGHT = ("Pending", "InProgress", "Delayed")


# ---------------------------------------------------------------------------
# building the remote command
# ---------------------------------------------------------------------------

def updater_args(ns: argparse.Namespace, *, check: bool) -> list[str]:
    """Translate our flags into the updater's flags."""
    out: list[str] = []
    if ns.rollback:
        out.append("--rollback")
    else:
        out += ["--ref", ns.ref]
        if check:
            out.append("--check")
    for flag, on in (
        ("--run-tests", ns.run_tests and not check),
        ("--stash", ns.stash),
        ("--force", ns.force),
        ("--allow-downgrade", ns.allow_downgrade),
        ("--no-restart", ns.no_restart and not check),
    ):
        if on and flag not in out:
            out.append(flag)
    return out


def env_prefix(pairs: list[str]) -> str:
    """``--env KEY=VALUE`` (repeatable) becomes ``export KEY=VALUE;`` for the remote shell."""
    parts = []
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key.replace("_", "").isalnum():
            sys.exit(f"--env expects KEY=VALUE, got {pair!r}")
        parts.append(f"export {key}={shlex.quote(value)};")
    return " ".join(parts)


def ssm_command(script: bytes, args: list[str], env: str) -> str:
    """One shell line for SSM: unpack the script to a temp file, run it, clean up, keep its exit code."""
    b64 = base64.b64encode(script).decode("ascii")
    return (
        "set -u; f=$(mktemp /tmp/update-holonbridge.XXXXXX); "
        f"echo {b64} | base64 -d > \"$f\"; "
        f"{env} bash \"$f\" {' '.join(shlex.quote(a) for a in args)}; rc=$?; "
        "rm -f \"$f\"; exit $rc"
    )


# ---------------------------------------------------------------------------
# transports
# ---------------------------------------------------------------------------

def run_ssm(ns: argparse.Namespace, script: bytes, args: list[str]) -> tuple[int, str]:
    try:
        import boto3  # type: ignore
    except ImportError:
        sys.exit("SSM mode needs boto3:  pip install boto3   (or use --ssh user@host)")

    session = boto3.Session(profile_name=ns.profile, region_name=ns.region)
    ssm = session.client("ssm")
    sent = ssm.send_command(
        InstanceIds=[ns.instance_id],
        DocumentName="AWS-RunShellScript",
        Comment="holon-bridge-python update",
        TimeoutSeconds=60,  # how long SSM may take to *deliver* the command
        Parameters={
            "commands": [ssm_command(script, args, env_prefix(ns.env))],
            "executionTimeout": [str(ns.timeout)],
        },
    )
    command_id = sent["Command"]["CommandId"]
    print(f"[deploy] SSM command {command_id} on {ns.instance_id} ({ns.region})", file=sys.stderr)

    shown = 0
    collected = ""
    time.sleep(2)  # the invocation record does not exist for a moment after send_command
    while True:
        try:
            inv = ssm.get_command_invocation(CommandId=command_id, InstanceId=ns.instance_id)
        except ssm.exceptions.InvocationDoesNotExist:
            time.sleep(1)
            continue
        out = inv.get("StandardOutputContent", "")
        if len(out) >= shown:
            print(out[shown:], end="", flush=True)
            shown = len(out)
        collected = out
        status = inv["Status"]
        if status not in IN_FLIGHT:
            break
        time.sleep(2)

    err = inv.get("StandardErrorContent", "")
    if err.strip():
        print(err, file=sys.stderr, end="" if err.endswith("\n") else "\n")
    if status != "Success":
        print(f"[deploy] SSM status: {status} (exit {inv.get('ResponseCode')})", file=sys.stderr)
        if len(collected) >= 24000:
            print("[deploy] output was truncated by SSM; the full log is on the host at "
                  "<install dir>/.git/holonbridge-update/update.log", file=sys.stderr)
    return (0 if status == "Success" else 1), collected


def run_ssh(ns: argparse.Namespace, script: bytes, args: list[str]) -> tuple[int, str]:
    remote = f"{env_prefix(ns.env)} bash -s -- {' '.join(shlex.quote(a) for a in args)}"
    cmd = ["ssh", "-o", "BatchMode=yes"]
    if ns.ssh_key:
        cmd += ["-i", ns.ssh_key]
    cmd += [ns.ssh, remote]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=False)
    assert proc.stdin and proc.stdout
    proc.stdin.write(script)
    proc.stdin.close()
    chunks: list[bytes] = []
    for line in proc.stdout:
        chunks.append(line)
        sys.stdout.write(line.decode("utf-8", "replace"))
        sys.stdout.flush()
    return proc.wait(), b"".join(chunks).decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = p.add_argument_group("where")
    where.add_argument("--instance-id", default=os.getenv("HB_AWS_INSTANCE_ID"),
                       help="EC2 instance id for SSM (env HB_AWS_INSTANCE_ID)")
    where.add_argument("--region", default=os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or DEFAULT_REGION)
    where.add_argument("--profile", default=os.getenv("AWS_PROFILE"), help="AWS CLI profile name")
    where.add_argument("--ssh", metavar="USER@HOST", help="use SSH instead of SSM")
    where.add_argument("--ssh-key", help="private key file for --ssh")
    what = p.add_argument_group("what")
    what.add_argument("--ref", default="main", help="branch, tag or commit to deploy (default: main)")
    what.add_argument("--rollback", action="store_true", help="return to the revision before the last update")
    what.add_argument("--run-tests", action="store_true", help="run the test suite on the host before restarting")
    what.add_argument("--stash", action="store_true", help="stash local edits to tracked files on the host")
    what.add_argument("--force", action="store_true", help="reinstall and restart even if already on the target")
    what.add_argument("--allow-downgrade", action="store_true")
    what.add_argument("--no-restart", action="store_true", help="install only; leave the running services alone")
    what.add_argument("--env", action="append", default=[], metavar="KEY=VALUE",
                      help="pass a setting to the updater, e.g. --env BRIDGE_UNIT=holonbridge.service (repeatable)")
    how = p.add_argument_group("how")
    how.add_argument("--check-only", action="store_true", help="show what would change and stop")
    how.add_argument("--yes", "-y", action="store_true", help="do not ask before applying")
    how.add_argument("--dry-run", action="store_true", help="print what would be sent and stop (nothing is contacted)")
    how.add_argument("--timeout", type=int, default=1800, help="seconds the update may run on the host (default 1800)")
    ns = p.parse_args(argv)
    if not ns.ssh and not ns.instance_id:
        p.error("give --instance-id (or set HB_AWS_INSTANCE_ID), or use --ssh user@host")
    return ns


def main(argv: list[str] | None = None) -> int:
    ns = parse(sys.argv[1:] if argv is None else argv)
    if not SCRIPT.is_file():
        sys.exit(f"cannot find {SCRIPT}")
    script = SCRIPT.read_bytes()
    runner = run_ssh if ns.ssh else run_ssm
    target = ns.ssh or f"{ns.instance_id} ({ns.region})"

    if ns.dry_run:
        for label, check in (("check", True), ("apply", False)):
            if ns.rollback and check:
                continue
            args = updater_args(ns, check=check)
            print(f"[dry-run] {label}: update-holonbridge.sh {' '.join(shlex.quote(a) for a in args)}")
        print(f"[dry-run] transport: {'ssh' if ns.ssh else 'ssm'} -> {target}; script {len(script)} bytes")
        return 0

    # Phase 1: look, change nothing. (A rollback has nothing to preview.)
    if not ns.rollback:
        print(f"[deploy] checking {target} for {ns.ref}...", file=sys.stderr)
        rc, out = runner(ns, script, updater_args(ns, check=True))
        if rc != 0:
            print("[deploy] the check failed; nothing was changed.", file=sys.stderr)
            return rc
        if ns.check_only:
            return 0
        if NOTHING_TO_DO in out and not ns.force:
            return 0
    elif ns.check_only:
        sys.exit("--rollback has no --check-only preview; it flips to the previously recorded revision")

    if not ns.yes:
        what = "roll back" if ns.rollback else f"deploy {ns.ref}"
        if input(f"\n[deploy] {what} on {target} now? Services will restart. [y/N] ").strip().lower() not in ("y", "yes"):
            print("[deploy] cancelled; nothing was changed.", file=sys.stderr)
            return 0

    # Phase 2: apply. The updater rolls itself back if the new version is unhealthy.
    rc, _ = runner(ns, script, updater_args(ns, check=False))
    if rc != 0:
        print("[deploy] FAILED. If the updater reported a rollback, the previous version is running again.",
              file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
