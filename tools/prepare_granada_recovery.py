"""Create one fresh recovery candidate without modifying the previous campaign."""
import argparse
import json
from pathlib import Path
import sys

from granada_engine import config, queue
from granada_engine.providers import probe_ollama

ROOT = config.ROOT
URL = "http://100.69.41.77:11434"
MODEL = "qwen3.5:4b"
TARGET = "tools/granada_dashboard_filters.js"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    args = parser.parse_args()
    campaign = args.campaign.resolve(strict=True)
    if campaign.parent.name != "granada-self" or campaign.parent.parent != ROOT.parent or not campaign.name.startswith("self-"):
        raise ValueError("unexpected campaign")
    source = campaign / "source"
    if not (source / ".git").is_dir() or not (source / ".michelslab" / "standalone-granada.json").is_file():
        raise ValueError("fresh standalone source clone required")
    if (source / TARGET).exists() or any((campaign / name).exists() for name in ("config.json", "state", "jobs")):
        raise ValueError("candidate not fresh")
    ready, detail = probe_ollama(URL, MODEL)
    print(detail, flush=True)
    if not ready:
        return 1
    raw = {
        "state_dir": str(campaign / "state"),
        "worktree_root": str(campaign / "jobs"),
        "engine": {"max_developers": 1, "attempt_limit": 1, "tick_seconds": 3, "session_timeout_seconds": 240},
        "repositories": {"michels-lab/granada": str(source)},
        "providers": [{"name": "ollama-native", "enabled": True, "command": ["python"],
                       "base_url": URL, "cost_model": "free", "local": False,
                       "cooldown_seconds": 60, "timeout_seconds": 240,
                       "models": [{"id": MODEL, "local": False, "ram_mb": 256}]}],
        "github": {"publish": "off"},
    }
    path = campaign / "config.json"
    with path.open("x", encoding="utf-8") as f:
        json.dump(raw, f, indent=2)
    cfg = config.load(ROOT, path)
    item = queue.make_item(item_id=campaign.name, title="Dashboard: task filtering module",
        repository="michels-lab/granada", branch="granada/" + campaign.name,
        brief="Create a standalone pure JavaScript module for Granada Dashboard task filters. Provide filterTasks(tasks, filters) returning a new array preserving ordering, exact repository and state filters, case-insensitive substring search across id,title,repository,model,provider and authorized targets, handling missing fields and no filters. Also provide summarizeStates(tasks) with counts for pending,running,done,blocked,failed,cancelled and total. CommonJS exports conditionally and browser global GranadaDashboardFilters. No I/O, network, DOM or external dependencies. Return complete source. Do not modify any other file.",
        verify_command=["node", "--check", TARGET], max_attempts=1)
    item.update(native_target=TARGET, native_edit=False)
    queue.append_items(ROOT, cfg, [item])
    print("Prepared fresh candidate:", path, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
