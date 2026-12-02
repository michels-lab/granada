"""Create one fresh recovery candidate without modifying the previous campaign."""
import argparse
import json
from pathlib import Path
import sys

from granada_engine import config, queue, recovery
from granada_engine.providers import probe_ollama

ROOT = config.ROOT
URL = "http://100.69.41.77:11434"
MODEL = "qwen3.5:4b"
TASKS = (
    ("worker-timeline", "tools/granada_dashboard_worker_timeline.js",
     "Dashboard: worker activity timeline",
     "Create a concise pure JavaScript module workerTimeline(events). Pair session.started with session.finished or session.failed by session ID, preserve chronological start order, compute finite nonnegative duration seconds from ISO timestamps when both are valid, include task and provider, leave unfinished end and duration null. No mutation, I/O or dependencies. CommonJS export and browser global GranadaWorkerTimeline. Return complete source."),
    ("resource-summary", "tools/granada_dashboard_resource_summary.js",
     "Dashboard: resource admission summary",
     "Create a concise pure JavaScript module resourceSummary(memory, sessions). Given total_mb and available_mb, return total, available, used percentage (null if unknown or invalid), running worker count and sum of valid nonnegative ram_mb for running sessions. Handle missing fields, no mutation. CommonJS export and browser global GranadaResourceSummary. No I/O or dependencies. Return complete source."),
    ("campaign-status", "tools/granada_dashboard_campaign_status.js",
     "Dashboard: campaign status and remaining work",
     "Create a concise pure JavaScript module campaignStatus(counts, engine). Return total, remaining pending plus running, completed, blocked plus failed, completion percentage (zero for empty), and a status label distinguishing running, stopped with remaining tasks, stopped with all done, stopped with failures, and empty. Handle missing values and never label a stopped engine as running. CommonJS export and browser global GranadaCampaignStatus. No I/O or dependencies. Return complete source."),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("--foamlens", action="store_true")
    parser.add_argument("--lab-local", action="store_true")
    args = parser.parse_args()
    campaign = args.campaign.resolve(strict=True)
    if campaign.parent.name != "granada-self" or campaign.parent.parent != ROOT.parent or not campaign.name.startswith("self-"):
        raise ValueError("unexpected campaign")
    source = campaign / "source"
    repository = "michels-lab/FoamLens" if args.foamlens else "michels-lab/granada"
    tasks = TASKS
    if args.foamlens:
        tasks = (("hd-annotations",
                  "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js",
                  "FoamLens: optional HD PNG scientific annotations",
                  "Create a standalone pure JavaScript canvas helper drawPhotoAnnotations(ctx, metadata, options). Draw an optional scalar legend using supplied ordered gradient stops, finite min/max and units, optional exact simulation time in seconds including zero, and optional supplied axis-triad image using drawImage. Never infer values, orientation or palettes. Use canvas pixel dimensions for proportional layout and independent booleans showLegend/showTime/showAxes; defaults false. Preserve canvas state with save/restore. Do not resize canvas, alter renderer or read DOM. Export via CommonJS and browser global FoamLensPhotoAnnotations. Keep the complete source below 5000 UTF-8 bytes, no verbose comments or examples. No I/O or dependencies."),)
    marker = source / ("README.md" if args.foamlens else ".michelslab/standalone-granada.json")
    if not (source / ".git").is_dir() or not marker.is_file():
        raise ValueError("fresh isolated source clone required")
    if any((source / target).exists() for _, target, _, _ in tasks) or any((campaign / name).exists() for name in ("config.json", "state", "jobs")):
        raise ValueError("candidate not fresh")
    model = "deepseek-coder:6.7b" if args.foamlens else MODEL
    url = URL
    if args.lab_local:
        if not args.foamlens or not recovery.lab_address_is_local():
            raise ValueError("local mode is restricted to the lab FoamLens campaign")
        local_url = "http://127.0.0.1:11434"
        if probe_ollama(local_url, model)[0]:
            url = local_url
    ready, detail = probe_ollama(url, model)
    print(detail, flush=True)
    if not ready:
        return 1
    timeout = 900 if args.foamlens else 240
    raw = {
        "state_dir": str(campaign / "state"),
        "worktree_root": str(campaign / "jobs"),
        "engine": {"max_developers": 1, "attempt_limit": 1, "tick_seconds": 3, "session_timeout_seconds": timeout},
        "repositories": {repository: str(source)},
        "providers": [{"name": "ollama-native", "enabled": True, "command": ["python"],
                       "base_url": URL, "cost_model": "free", "local": False,
                       "cooldown_seconds": 60, "timeout_seconds": timeout,
                       "models": [{"id": model, "local": False, "ram_mb": 256}]}],
        "github": {"publish": "off"},
    }
    if args.lab_local:
        raw["engine"]["ram"] = {"reserved_mb": 1536, "max_committed_mb": 8192}
        provider = raw["providers"][0]
        provider.update(base_url=url, local=True)
        provider["models"][0].update(local=True, ram_mb=recovery.LOCAL_RAM_MB)
    path = campaign / "config.json"
    with path.open("x", encoding="utf-8") as f:
        json.dump(raw, f, indent=2)
    cfg = config.load(ROOT, path)
    items = []
    for suffix, target, title, brief in tasks:
        item_id = campaign.name + "-" + suffix
        item = queue.make_item(item_id=item_id, title=title,
            repository=repository, branch="granada/" + item_id,
            brief=brief, verify_command=["node", "--check", target], max_attempts=1)
        item.update(native_target=target, native_edit=False)
        items.append(item)
    queue.append_items(ROOT, cfg, items)
    print("Prepared fresh candidate:", path, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
