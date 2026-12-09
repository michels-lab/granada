"""Master authority bridge: deterministic planning and non-force claim publication.

No generated commands, no force push, no automatic stale takeover. The
planner is read-only. Mutations require an explicit approved task and a
dedicated clean master checkout. No integration/release authority is granted.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from functools import wraps
from .store import file_lock, save_json

from . import quiet_process, strict_json

MASTER = "michels-lab/Michel-Software-Standards"
REMOTE = "https://github.com/" + MASTER + ".git"
CLAIMS = ".michelslab/task-claims.json"
HANDOFFS = ".michelslab/task-handoffs.json"
QUEUE = "reports/action-queue.json"
APPS = ".michelslab/apps.json"
PRIORITY = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
from . import product_policy
SUPPORTED = product_policy.SOURCE_APPS


class BridgeError(RuntimeError):
    pass


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def index_items(document):
    items = document.get("items")
    if document.get("version") != 7 or not isinstance(items, list):
        raise BridgeError("invalid master queue")
    index = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise BridgeError("invalid master task")
        if item["id"] in index:
            raise BridgeError("duplicate master task")
        index[item["id"]] = item
    return index


def validate_claims(document):
    from .source_contract import valid_claim_metadata
    if document.get("version") != 1 or not isinstance(document.get("claims"), dict):
        raise BridgeError("invalid master claims")
    if not isinstance(document.get("history"), list):
        raise BridgeError("invalid master claim history")
    for key, claim in document["claims"].items():
        if (not isinstance(claim, dict) or claim.get("task_id") != key
                or not isinstance(claim.get("repository"), str) or not claim["repository"]
                or not isinstance(claim.get("owner"), str) or not claim["owner"]):
            raise BridgeError("invalid claim entry")
        if "granada_contract" in claim and not valid_claim_metadata(claim["granada_contract"]):
            raise BridgeError("invalid reviewed package claim")
    return document["claims"]


def plan(queue, claims, registry, approved=(), excluded=()):
    """Return all selected app tasks, reasons and dispatch eligibility.

    approved contains explicit task IDs whose bounded implementation
    contracts have been independently reviewed. Natural-language backlog
    entries are never interpreted as shell commands.
    """
    items = index_items(queue)
    reservations = validate_claims(claims)
    try:
        product_policy.registry_index(registry)
    except ValueError as exc:
        raise BridgeError("invalid master app registry") from exc
    apps = SUPPORTED
    approved, excluded = set(approved), set(excluded)
    rows = []
    for task_id, item in items.items():
        repo = item.get("repository")
        if not isinstance(repo,str):
            raise BridgeError("invalid task repository identity")
        if repo not in apps:
            continue
        priority = item.get("priority")
        handoff = item.get("last_handoff") or {}
        if not isinstance(handoff, dict):
            raise BridgeError("invalid handoff summary")
        if product_policy.blocked_reason(repo, registry):
            reason = "product admission held by master"
        elif task_id in reservations:
            reason = "claimed; no automatic takeover"
        elif any(c["repository"].casefold() == repo.casefold() for c in reservations.values()):
            reason = "repository reserved; avoid overlapping work"
        elif item.get("claim_status") != "unclaimed":
            reason = "queue claim status requires reconciliation"
        elif task_id in excluded:
            reason = "already attempted in this campaign"
        elif item.get("execution") != "ready" or priority not in PRIORITY:
            reason = "not ready for automated execution"
        elif item.get("capability") not in ("implementation", "qa"):
            reason = "requires a different capability or human approval"
        elif handoff.get("status") == "completed" or handoff.get("evidence_status") == "verified":
            reason = "reconcile existing evidence or PR before new work"
        elif task_id not in approved:
            reason = "missing reviewed bounded execution contract"
        else:
            reason = "eligible"
        rows.append({"id": task_id, "repository": repo, "priority": priority,
                     "title": item.get("title", task_id), "eligible": reason == "eligible",
                     "reason": reason})
    return sorted(rows, key=lambda r: (PRIORITY.get(r["priority"], 9), r["id"]))


def serialized(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self.transaction():
            return method(self, *args, **kwargs)
    return locked


class MasterCheckout:
    """Read and mutate only the authoritative main using a dedicated checkout.

    Git commits are based on the fetched main SHA and published with a normal
    fast-forward push. A competing update causes rejection; callers must stop
    and reconcile rather than force or silently retry.
    """
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not (self.root / ".git").is_dir():
            raise BridgeError("dedicated master clone required")
        if self.git("remote", "get-url", "origin").rstrip("/") not in (REMOTE, REMOTE[:-4]):
            raise BridgeError("unexpected master origin")
        if self.git("remote", "get-url", "--push", "origin").rstrip("/") not in (REMOTE, REMOTE[:-4]):
            raise BridgeError("unexpected master push destination")

    def git(self, *args):
        import os
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
                   GIT_NO_REPLACE_OBJECTS="1")
        result = quiet_process.run(
            ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
             "-c", "maintenance.auto=false", "-C", str(self.root), *args],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="strict", timeout=60)
        if result.returncode:
            raise BridgeError("master git operation failed: " + args[0])
        return result.stdout.strip()

    def transaction(self):
        # Serialize fetch/checkout/commit/publication inside a shared clone.
        # Separate clones still contend via the non-force remote push.
        return file_lock(self.root / ".git" / "granada-authority.lock")

    @property
    def pending_path(self):
        return self.root / ".git" / "granada-pending-transaction.json"

    def pending_transaction(self):
        try:
            self.pending_path.lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise BridgeError("unreadable pending transaction") from exc
        try:
            if self.pending_path.is_symlink() or not self.pending_path.is_file():
                raise ValueError("invalid transaction file type")
            with self.pending_path.open("rb") as stream:
                raw = stream.read(32_001)
            if len(raw) > 32_000:
                raise ValueError("oversize transaction")
            doc = strict_json.loads(raw.decode("utf-8"))
        except (OSError, ValueError, RecursionError) as exc:
            raise BridgeError("invalid pending transaction; preserve for review") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("base"), str) or not re.fullmatch(r"[0-9a-f]{40}", doc["base"]):
            raise BridgeError("invalid pending transaction; manual reconciliation required")
        # Older records remain visible but can never be automatically cleared.
        if set(doc) == {"base", "commit"}:
            if isinstance(doc["commit"], str) and re.fullmatch(r"[0-9a-f]{40}", doc["commit"]):
                return doc
            raise BridgeError("invalid legacy pending transaction")
        if (set(doc) != {"base", "commit", "message", "phase"}
                or not isinstance(doc["message"], str)
                or not re.fullmatch(r"(claim|heartbeat|release) [A-Za-z0-9][A-Za-z0-9_.:/-]{0,179}", doc["message"])):
            raise BridgeError("invalid pending transaction; preserve for review")
        if doc["phase"] == "commit_intent" and doc["commit"] is None:
            return doc
        if (doc["phase"] != "push_intent" or not isinstance(doc["commit"], str)
                or not re.fullmatch(r"[0-9a-f]{40}", doc["commit"]) or doc["commit"] == doc["base"]):
            raise BridgeError("invalid pending transaction; manual reconciliation required")
        return doc

    def reconcile_pending(self, remote_head):
        pending = self.pending_transaction()
        if pending is None:
            return None
        # A crash before the local commit has no unambiguous published identity.
        # Never guess from the current HEAD or replay the transaction.
        if pending.get("phase") != "push_intent":
            raise BridgeError("pre-commit or legacy transaction requires independent review")
        message = pending.get("message")
        if not isinstance(message, str) or not re.fullmatch(
                r"(claim|heartbeat|release) [A-Za-z0-9][A-Za-z0-9_.:/-]{0,179}", message):
            raise BridgeError("unknown transaction scope; preserve journal")
        base, commit = pending["base"], pending["commit"]
        if (not isinstance(remote_head, str) or not re.fullmatch(r"[0-9a-f]{40}", remote_head)
                or base == commit):
            raise BridgeError("invalid published transaction identity")
        try:
            self.git("merge-base", "--is-ancestor", commit, remote_head)
            if self.git("show", "-s", "--format=%P", commit) != base:
                raise BridgeError("transaction parent mismatch")
            if self.git("show", "-s", "--format=%s", commit) != "granada: " + message:
                raise BridgeError("transaction subject mismatch")
            paths = set(self.git("diff-tree", "--no-commit-id", "--no-renames",
                                 "--no-ext-diff", "-r", "--name-only", base, commit).splitlines())
            expected = {CLAIMS, HANDOFFS} if message.startswith("release ") else {CLAIMS}
            if paths != expected:
                raise BridgeError("transaction path scope mismatch")
            task_id = message.split(" ", 1)[1]
            before_doc = strict_json.loads(self.git("show", base + ":" + CLAIMS))
            after_doc = strict_json.loads(self.git("show", commit + ":" + CLAIMS))
            before = validate_claims(before_doc)
            after = validate_claims(after_doc)
            if {k:v for k,v in before_doc.items() if k not in ("claims", "history")} != {
                    k:v for k,v in after_doc.items() if k not in ("claims", "history")}:
                raise BridgeError("transaction changed claim policy")
            if not message.startswith("release ") and before_doc["history"] != after_doc["history"]:
                raise BridgeError("transaction changed claim history")
            if {k:v for k,v in before.items() if k != task_id} != {
                    k:v for k,v in after.items() if k != task_id}:
                raise BridgeError("transaction changed unrelated reservations")
            action = message.split(" ", 1)[0]
            old, new = before.get(task_id), after.get(task_id)
            if action == "claim":
                if old is not None or not new or not new["owner"].startswith("granada-"):
                    raise BridgeError("invalid claim transition")
            elif action == "heartbeat":
                if not old or not new or {k:v for k,v in old.items() if k != "heartbeat_at"} != {
                        k:v for k,v in new.items() if k != "heartbeat_at"}:
                    raise BridgeError("invalid heartbeat transition")
            else:
                if not old or new is not None:
                    raise BridgeError("invalid release transition")
                before_handoffs = strict_json.loads(self.git("show", base + ":" + HANDOFFS))
                handoffs = strict_json.loads(self.git("show", commit + ":" + HANDOFFS))
                self._verify_release_history(task_id, old, before_doc, after_doc,
                                             before_handoffs, handoffs)
            if self.git("ls-remote", "--exit-code", "origin", "refs/heads/main").split() != [
                    remote_head, "refs/heads/main"]:
                raise BridgeError("master moved during publication proof")
        except (BridgeError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
            raise BridgeError("unpublished or ambiguous master transaction; preserve checkout and reconcile") from exc
        self.pending_path.unlink()
        return {"state": "published_transaction_reconciled", "commit": commit,
                "master_sha": remote_head, "action": action, "dispatch_allowed": False,
                "claim_mutation_allowed": False, "production_hold": True}

    @staticmethod
    def _verify_release_history(task_id, old, before, after, prior, current):
        """Accept only one correlated append; never erase unrelated history.

        Master history pruning is deliberately held for independent review.
        """
        for doc in (prior, current):
            if (not isinstance(doc, dict) or type(doc.get("version")) is not int
                    or doc["version"] != 1 or not isinstance(doc.get("latest"), dict)
                    or not isinstance(doc.get("history"), list)):
                raise BridgeError("invalid release handoff inventory")
        if {k:v for k,v in prior.items() if k not in ("latest","history")} != {
                k:v for k,v in current.items() if k not in ("latest","history")}:
            raise BridgeError("release changed handoff policy")
        if {k:v for k,v in prior["latest"].items() if k != task_id} != {
                k:v for k,v in current["latest"].items() if k != task_id}:
            raise BridgeError("release changed unrelated handoffs")
        h = current["latest"].get(task_id)
        if (not isinstance(h, dict) or h.get("task_id") != task_id
                or h.get("repository") != old["repository"] or h.get("from_owner") != old["owner"]
                or h.get("from_role") != old.get("role") or h.get("branch") != old.get("branch")
                or h.get("status") != "released" or h.get("evidence_status") != "blocked"
                or not isinstance(h.get("handoff_id"), str) or not h["handoff_id"]
                or not isinstance(h.get("blockers"), list) or not h["blockers"]):
            raise BridgeError("release handoff mismatch")
        if (any(isinstance(row,dict) and row.get("handoff_id") == h["handoff_id"] for row in prior["history"])
                or current["history"] != prior["history"] + [h]):
            raise BridgeError("release handoff history not a unique append")
        if len(after["history"]) != len(before["history"])+1 or after["history"][:-1] != before["history"]:
            raise BridgeError("release claim history not a unique append")
        closed = after["history"][-1]
        if (not isinstance(closed, dict) or any(closed.get(k) != v for k,v in old.items())
                or closed.get("status") != "released" or closed.get("handoff_id") != h["handoff_id"]):
            raise BridgeError("release archive identity mismatch")

    @serialized
    def recover_publication(self):
        """Prove an already published transaction without checkout/reset/push."""
        pending = self.pending_transaction()
        if pending is None:
            return {"state": "no_pending_transaction", "dispatch_allowed": False,
                    "claim_mutation_allowed": False, "production_hold": True}
        if pending.get("phase") != "push_intent":
            raise BridgeError("pre-commit transaction needs independent review")
        self.git("fetch", "--no-tags", "--no-recurse-submodules", "origin", "refs/heads/main")
        remote_head = self.git("rev-parse", "--verify", "FETCH_HEAD")
        return self.reconcile_pending(remote_head)

    def refresh(self):
        if self.git("status", "--porcelain", "--untracked-files=all"):
            raise BridgeError("master checkout dirty; preserve existing work")
        self.git("fetch", "--no-tags", "origin", "refs/heads/main")
        base = self.git("rev-parse", "FETCH_HEAD")
        if not re.fullmatch(r"[0-9a-f]{40}", base):
            raise BridgeError("invalid master head")
        self.reconcile_pending(base)
        self.git("checkout", "--detach", base)
        return base

    def document(self, path):
        try:
            return strict_json.loads((self.root / path).read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as exc:
            raise BridgeError("invalid master document") from exc

    def current_queue(self):
        queue = self.document(QUEUE)
        handoffs = self.document(HANDOFFS)
        if not isinstance(handoffs.get("latest"), dict):
            raise BridgeError("invalid master handoffs")
        for item in index_items(queue).values():
            if item["id"] in handoffs["latest"]:
                item["last_handoff"] = handoffs["latest"][item["id"]]
        return queue

    @serialized
    def read_plan(self, approved=(), excluded=(), *, fetch=False):
        # Never check out or mutate the worktree to display the backlog.
        # Fetch is explicit and updates only Git's object/ref metadata.
        if fetch:
            from .lab_preflight import _authority_snapshot_locked, PreflightError
            try:
                snapshot = _authority_snapshot_locked(self)
            except (PreflightError, ValueError) as exc:
                raise BridgeError("fresh master planning snapshot unavailable") from exc
            base = snapshot["sha"]
            queue, claims, apps, handoffs = (snapshot[k] for k in ("queue", "claims", "registry", "handoffs"))
        else:
            if self.pending_transaction() is not None:
                raise BridgeError("master transaction unresolved")
            base = self.git("rev-parse", "--verify", "refs/remotes/origin/main")
            if not re.fullmatch(r"[0-9a-f]{40}", base):
                raise BridgeError("invalid master snapshot")
            try:
                queue, claims, apps, handoffs = (strict_json.loads(self.git("show", base + ":" + p))
                                                   for p in (QUEUE, CLAIMS, APPS, HANDOFFS))
            except (ValueError, RecursionError) as exc:
                raise BridgeError("invalid cached master document") from exc
        if not isinstance(handoffs.get("latest"), dict):
            raise BridgeError("invalid master handoffs")
        for item in index_items(queue).values():
            if item["id"] in handoffs["latest"]:
                item["last_handoff"] = handoffs["latest"][item["id"]]
        active = validate_claims(claims)
        return {"master_sha": base, "fetched": fetch,
                "tasks": plan(queue, claims, apps, approved, excluded),
                "reservations": [{"task_id": task_id, "repository": c["repository"],
                                  "owner": c["owner"], "heartbeat_at": c.get("heartbeat_at"),
                                  "cluster": c.get("granada_cluster")}
                                 for task_id, c in sorted(active.items())]}

    @serialized
    def claim(self, task_id, owner, branch, *, approved, node=None, contract=None):
        if not re.fullmatch(r"granada-[A-Za-z0-9_.-]{1,100}", owner):
            raise BridgeError("unique Granada owner required")
        if not re.fullmatch(r"granada/[A-Za-z0-9_.-]{1,120}", branch) or branch.endswith(".lock") or ".." in branch:
            raise BridgeError("invalid candidate branch")
        base = self.refresh()
        queue, doc, apps = self.current_queue(), self.document(CLAIMS), self.document(APPS)
        eligible = {r["id"]: r for r in plan(queue, doc, apps, approved) if r["eligible"]}
        if task_id not in eligible:
            raise BridgeError("task not eligible; no claim published")
        if contract is not None:
            from .source_contract import PackageContract
            if (not isinstance(contract, PackageContract) or node is None
                    or contract.task_id != task_id
                    or contract.repository != eligible[task_id]["repository"]):
                raise BridgeError("package claim scope mismatch")
        timestamp = now_iso()
        claim = {"task_id": task_id, "repository": eligible[task_id]["repository"],
                 "owner": owner, "role": "app-maintainer", "branch": branch,
                 "source": "automation", "claimed_at": timestamp, "heartbeat_at": timestamp}
        if node is not None:
            from .cluster import Node, assert_capacity
            if not isinstance(node, Node) or not owner.startswith("granada-" + node.node_id + "-"):
                raise BridgeError("cluster owner must identify its execution node")
            assert_capacity(node, validate_claims(doc))
            claim["granada_cluster"] = node.claim_metadata()
        if contract is not None:
            claim["granada_contract"] = contract.claim_metadata()
        doc["claims"][task_id] = claim
        commit = self.publish_claims(doc, base, "claim " + task_id)
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise BridgeError("published claim lacks commit evidence")
        # A successful push is not enough if another update superseded it.
        if self.git("ls-remote", "--exit-code", "origin", "refs/heads/main").split() != [commit, "refs/heads/main"]:
            raise BridgeError("master moved after claim publication; reconcile")
        return {**claim, "claim_commit": commit}

    @serialized
    def verify_claim(self, claim):
        """Re-read exact published authority immediately before execution.

        Does not grant production authorization; a later remote change still
        requires runtime fencing. Used by the development scheduler contract.
        """
        from .lab_preflight import _authority_snapshot_locked
        from .authority_review import review
        snapshot = _authority_snapshot_locked(self)
        result = review(claim, snapshot)
        if result["status"] != "structural_match":
            raise BridgeError("published claim no longer matches authority")
        active = snapshot["claims"]["claims"].get(claim["task_id"], {})
        if active.get("granada_cluster") != claim.get("granada_cluster"):
            raise BridgeError("claim host identity changed")
        if active.get("granada_contract") != claim.get("granada_contract"):
            raise BridgeError("reviewed package claim changed")
        return True

    @serialized
    def verify_handoff(self, row):
        """Read published handoff proof; never write or release a master claim."""
        from .lab_preflight import _authority_snapshot_locked, PreflightError
        from .cluster_review import handoff_proof
        try:
            snapshot = _authority_snapshot_locked(self)
        except PreflightError as exc:
            raise BridgeError("master handoff observation blocked") from exc
        claim_commit = row.get("claim_commit")
        if not isinstance(claim_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", claim_commit):
            raise BridgeError("invalid historical claim commit")
        self.git("merge-base", "--is-ancestor", claim_commit, snapshot["sha"])
        prior = validate_claims(strict_json.loads(self.git("show", claim_commit + ":" + CLAIMS)))
        original = prior.get(row.get("task_id"), {})
        if (original.get("owner") != row.get("owner")
                or original.get("branch") != row.get("branch")
                or original.get("repository") != row.get("repository")):
            raise BridgeError("historical claim identity mismatch")
        if row.get("contract_schema") == 2:
            from .source_contract import valid_claim_metadata
            expected = {"schema": 2, "sha256": row.get("contract_sha256"),
                        "base_sha": row.get("base_sha")}
            if not valid_claim_metadata(expected) or original.get("granada_contract") != expected:
                raise BridgeError("historical package claim mismatch")
        elif "granada_contract" in original or row.get("contract_schema") is not None:
            raise BridgeError("package claim cannot use legacy reconciliation")
        proof = handoff_proof(row, snapshot)
        if self.git("ls-remote", "--exit-code", "origin", "refs/heads/main").split() != [
                snapshot["sha"], "refs/heads/main"]:
            raise BridgeError("master moved during handoff verification")
        return proof

    @serialized
    def heartbeat(self, task_id, owner):
        base = self.refresh()
        doc = self.document(CLAIMS)
        claim = validate_claims(doc).get(task_id)
        if not claim or claim["owner"] != owner or not owner.startswith("granada-"):
            raise BridgeError("cannot renew a claim owned by another worker")
        stamp = now_iso()
        if claim.get("heartbeat_at") == stamp:
            return base
        claim["heartbeat_at"] = stamp
        return self.publish_claims(doc, base, "heartbeat " + task_id)

    @serialized
    def release(self, task_id, owner, *, outcome, blockers):
        """Publish a blocked/review-required handoff, never a completion."""
        import os
        import sys
        base = self.refresh()
        doc = self.document(CLAIMS)
        claim = validate_claims(doc).get(task_id)
        if not claim or claim["owner"] != owner or not owner.startswith("granada-"):
            raise BridgeError("cannot release a claim owned by another worker")
        if not outcome.strip() or not blockers or not all(isinstance(b, str) and b.strip() for b in blockers):
            raise BridgeError("release requires a concrete handoff and blockers")
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        script = self.root / "tools" / "manage_task_claims.py"
        command = [sys.executable, "-E", "-B", str(script), "release", task_id,
                   "--owner", owner, "--outcome", outcome, "--evidence-status", "blocked"]
        for blocker in blockers:
            command.extend(["--blocker", blocker])
        result = quiet_process.run(command, cwd=str(self.root), env=env,
                                   stdin=subprocess.DEVNULL, capture_output=True,
                                   text=True, timeout=30)
        if result.returncode:
            raise BridgeError("master rejected structured handoff")
        after = self.document(CLAIMS)
        handoff = self.document(HANDOFFS).get("latest", {}).get(task_id, {})
        if task_id in validate_claims(after) or handoff.get("from_owner") != owner or handoff.get("status") != "released":
            raise BridgeError("handoff transaction incomplete")
        return self.commit_paths(base, (CLAIMS, HANDOFFS), "release " + task_id)

    def publish_claims(self, document, base, message):
        validate_claims(document)
        if self.git("rev-parse", "HEAD") != base or self.git("status", "--porcelain", "--untracked-files=all"):
            raise BridgeError("master changed during reservation")
        path = self.root / CLAIMS
        if path.is_symlink() or not path.is_file():
            raise BridgeError("invalid claim file")
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return self.commit_paths(base, (CLAIMS,), message)

    def commit_paths(self, base, paths, message):
        if self.git("rev-parse", "HEAD") != base:
            raise BridgeError("master changed during transaction")
        if self.git("ls-files", "--others", "--exclude-standard"):
            raise BridgeError("unexpected untracked master files")
        changed = set(self.git("diff", "--name-only", "HEAD").splitlines())
        if changed != set(paths):
            raise BridgeError("unexpected master mutation")
        self.git("add", "--", *paths)
        if set(self.git("diff", "--cached", "--name-only").splitlines()) != set(paths):
            raise BridgeError("unexpected staged mutation")
        # Fence before creating the local commit as well as before push.
        # If the process dies in this window, a later refresh refuses to
        # reset the checkout until the ambiguous transaction is reviewed.
        if self.pending_path.exists():
            raise BridgeError("previous transaction unresolved")
        with self.pending_path.open("x", encoding="utf-8") as handle:
            json.dump({"base": base, "commit": None, "message": message,
                       "phase": "commit_intent"}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        self.git("-c", "commit.gpgsign=false", "commit", "-m", "granada: " + message)
        if self.git("rev-parse", "HEAD^") != base:
            raise BridgeError("unexpected claim commit parent")
        commit = self.git("rev-parse", "HEAD")
        # Persist before network I/O so a crash or ambiguous response cannot
        # silently discard a claim or let a worker dispatch without proof.
        save_json(self.pending_path, {"base": base, "commit": commit, "message": message,
                                      "phase": "push_intent"})
        self.git("-c", "push.followTags=false", "push", "--no-force", "origin", "HEAD:refs/heads/main")
        self.git("fetch", "--no-tags", "origin", "refs/heads/main")
        remote_head = self.git("rev-parse", "FETCH_HEAD")
        self.reconcile_pending(remote_head)
        return commit
