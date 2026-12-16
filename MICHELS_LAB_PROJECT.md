# Granada - Michel's Lab project brief

Granada is the autonomous software-development platform owned by Michel's Lab.
This repository is the standalone product. It is developed through GitHub,
Orca and Operacion Granada under the engineering authority of
`michels-lab/Michel-Software-Standards`.

## Current program

Finite scope: make the standalone engine production-ready without executing a
release. The current block adds offline CI, persistent multi-repository
coordination, dependency and duplicate handling, worker/host leases, safe
pause/resume control, recovery guidance, tests and documentation.

## Hard boundaries

- No merge to `main`, no release, no deployment and no production cutover.
- Granada must not develop itself or other real applications during this block.
- Free resources only; no paid service is required or approved.
- The dashboard never starts, stops, repairs or publishes anything. Its only
  write is a validated pause/resume request to the engine control inbox.
- Local ledger leases are coordination evidence, never claim or release
  authority. The master claim ledger remains authoritative.
- CI green is not runtime or owner acceptance.

## Progress and evidence

- [Progress](docs/PROJECT_PROGRESS.md)
- [Project log](docs/PROJECT_LOG.md)
- [Roadmap and release gates](docs/ROADMAP.md)
- [Multi-repository ledger](docs/LEDGER.md)
- [Dashboard](docs/GRANADA_DASHBOARD.md)
- [Standards authority](https://github.com/michels-lab/Michel-Software-Standards)

## Release gates

Exact-head Windows/Linux CI on Python 3.12/3.14, verified coordination and
claims authority, multi-host admission and recovery, agent isolation and
negative regressions, complete operator controls and recovery, independent
integration and runtime acceptance, then explicit owner authorization. None is
complete based on historic campaign output.
