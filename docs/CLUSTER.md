# Granada cluster — three-node rollout

Owner-directed topology: EliteBook, lab PC and home laptop can become
independent execution nodes. Main Repo is the task/reservation authority;
no single Windows workstation is assumed to be always available.

## Admission

- Node IDs: elitebook, lab, home. One worker per execution node and one
  reservation per physical inference host initially. A remote worker using
  lab inference consumes the lab inference slot, not an additional model.
- Default endpoint is loopback on each machine. The previously verified
  private lab endpoint is the only remote fallback in the initial profile.
- Qwen 3.5 4B is the initial free model. Local inference preflight requires
  6144 MB available RAM, remote coordination 1024 MB. These are conservative
  enrollment thresholds, not a guarantee of safe runtime performance.
- Task and cluster host metadata share the same authoritative claim commit.
  Non-fast-forward publication, unknown legacy Orca/Granada reservations,
  conflicting host usage and stale claims are fail-closed; no force takeover.
- Existing incident hold and Orca guard remain. An open Orca GUI on one
  machine must not be mistaken for proof that its remote jobs are stopped.
  All actual workers need shared admission before simultaneous launch.
- Read-only enrollment checks model reachability, loaded models, memory,
  tools and local Orca state. It does not download models, bind ports, start
  workers or publish claims. No public Ollama exposure.

## Durable leases

The local ledger now implements machine coordination without launching work:
register each execution host/worker, lease a dependency-ready task, heartbeat
or renew the lease, and reap expired leases. Host exclusivity and worker
capacity are enforced before a lease is granted, and a live lease cannot be
stolen. See [LEDGER.md](LEDGER.md) for the commands. The shared master claim
ledger remains the authority for tracked work, so a local lease is coordination
evidence, never release permission.

## Preflight

From an independent Granada checkout, run:

```powershell
python -B -m unittest discover -s tools -p test_granada_cluster.py -v
python -B -m unittest discover -s tools -p test_granada_master_bridge.py -v
python -B tools/granada_cluster_probe.py lab
```

Replace lab with elitebook or home on the corresponding machine.
Optional --use-lab checks the shared lab endpoint instead of loopback.
It does not increase the number of independent inference slots.

## Rollout gate

The policy, claim metadata and probe are implemented, not a live cluster.
Need actual machine enrollment, approved bounded task contracts, concurrent
claim conflict integration tests, owner-only release/heartbeat integration,
durable handoff, and wiring into the coordinator's currently disabled
tracked-task path. Preserve isolated source candidates and do not publish
releases. Do not run multiple existing standalone recovery launchers across
machines: they do not yet acquire shared cluster admission.
