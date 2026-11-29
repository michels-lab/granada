# Granada

Autonomous AI software development platform by Michel’s Lab.

[Engineering authority](https://github.com/michels-lab/Michel-Software-Standards) · Private independent project.

## Getting started

Requires Python 3.10+, Git and optionally Node.js. Open the local monitor:
```powershell
python -B tools/granada_dashboard.py
```
Read [migration notes](docs/MIGRATION.md), [dashboard guide](docs/GRANADA_DASHBOARD.md), and [roadmap](docs/ROADMAP.md).

Run tests:
```powershell
python -B -m unittest discover -s tools -p "test_granada*.py" -v
```

Existing operational evidence originates in the former standards repository; it is not fresh QA of this standalone checkout. No automatic release or production cutover. The standalone engine must not claim master-governed work until the authority bridge is implemented and verified. Dashboard development is a first-class project; self-development must target a separate worktree, never the active engine or dashboard.
