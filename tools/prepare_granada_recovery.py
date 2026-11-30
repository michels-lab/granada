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
TASKS = (
    ("session-metrics", "tools/granada_dashboard_session_metrics.js",
     "Dashboard: session duration metrics",
     "Create a pure JavaScript module summarizeSessions(sessions) returning completed count, failed count, mean and maximum duration seconds for finished sessions with finite nonnegative seconds, null duration metrics when unavailable. Ignore missing and invalid values. Export CommonJS and a browser global GranadaSessionMetrics. No I/O or dependencies. Return complete concise code."),
    ("incident-summary", "tools/granada_dashboard_incident_summary.js",
     "Dashboard: incident reason summary",
     "Create a pure JavaScript function summarizeIncidents(tasks) grouping blocked and failed tasks by last_reason (missing becomes Unknown), returning arrays of objects with reason,count,taskIds in descending count then alphabetic reason order. Do not mutate input. CommonJS export and browser global GranadaIncidentSummary. No I/O or dependencies. Return complete concise code."),
    ("queue-order", "tools/granada_dashboard_queue_order.js",
     "Dashboard: queue ordering",
     "Create a pure JavaScript function orderPending(tasks) returning a new array of pending tasks ordered by priority P0,P1,P2,P3 then created_at then id, handling missing fields and unknown priority last. Do not mutate input. CommonJS export and browser global GranadaQueueOrder. No I/O or dependencies. Return complete concise code."),
)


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
    if any((source / target).exists() for _, target, _, _ in TASKS) or any((campaign / name).exists() for name in ("config.json", "state", "jobs")):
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
    items = []
    for suffix, target, title, brief in TASKS:
        item_id = campaign.name + "-" + suffix
        item = queue.make_item(item_id=item_id, title=title,
            repository="michels-lab/granada", branch="granada/" + item_id,
            brief=brief, verify_command=["node", "--check", target], max_attempts=1)
        item.update(native_target=target, native_edit=False)
        items.append(item)
    queue.append_items(ROOT, cfg, items)
    print("Prepared fresh candidate:", path, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
