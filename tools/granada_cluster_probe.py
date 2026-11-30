#!/usr/bin/env python3
"""Read-only enrollment preflight. Does not install, register or start workers."""
import argparse
import json
import platform
import shutil
import urllib.request

from granada_engine import cluster, resources
from granada_engine.providers import probe_ollama
from granada_engine.recovery import windows_process_names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node", choices=sorted(cluster.NODES))
    parser.add_argument("--use-lab", action="store_true")
    args = parser.parse_args()
    node = cluster.node_profile(args.node, args.use_lab)
    ram = resources.memory()
    installed, detail = probe_ollama(node.endpoint, node.model)
    active = None
    if installed:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(node.endpoint + "/api/ps", timeout=8) as response:
                models = json.load(response)["models"]
                if not isinstance(models, list):
                    raise ValueError("invalid model list")
                active = bool(models)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    orca_open = "orca.exe" in windows_process_names()
    ready, reason = cluster.admission(node, free_mb=ram.available_mb,
        installed=installed, other_inference=(active is not False), orca_open=orca_open)
    tools = {name: bool(shutil.which(name)) for name in ("git", "node", "ollama", "tailscale")}
    print(json.dumps({
        "node": node.node_id, "inference_host": node.inference_host,
        "model": node.model, "system": platform.system(), "processor": platform.machine(),
        "ram_total_mb": ram.total_mb, "ram_available_mb": ram.available_mb,
        "tools": tools, "model_installed": installed, "model_detail": detail,
        "inference_busy_or_loaded": active, "orca_open": orca_open,
        "preflight_passed": ready and tools["git"] and tools["node"],
        "reason": reason if tools["git"] and tools["node"] else "Git and Node.js required",
        "registered": False, "worker_started": False
    }, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
