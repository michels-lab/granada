"""Indexed deterministic dependency evaluation for local ledger and queue.

Read-only lookup and bounded iterative blocking propagation. No worker,
provider, file or authority operation is performed here.
"""
from collections import deque


class Graph:
    def __init__(self, rows, blocking_states):
        self.rows=rows
        self.blocking=frozenset(blocking_states)
        self.by_id={}
        self.children={}
        for row in rows:
            self.by_id.setdefault(row.get("id"),row)
            for dep in row.get("depends_on",[]) or []:
                self.children.setdefault(dep,[]).append(row)

    def status(self,row):
        waiting,blocking=[],[]
        for dep in row.get("depends_on",[]) or []:
            parent=self.by_id.get(dep)
            if parent is None:
                blocking.append(f"{dep} is missing")
            elif parent.get("state")=="done":
                continue
            elif parent.get("state") in self.blocking:
                blocking.append(f"{dep} is {parent['state']}")
            else:
                waiting.append(f"{dep} is {parent.get('state') or 'pending'}")
        return ("blocked",blocking) if blocking else ("waiting",waiting) if waiting else ("ready",[])

    def reconcile(self,mark):
        """Propagate known failures to a fixed point, independent of row order.

        Only pending rows change. Each row is marked once and each outgoing
        edge is visited once; running/leased/terminal evidence is preserved.
        """
        changed=[]
        frontier=deque()
        for row in self.rows:
            if row.get("state")!="pending":
                continue
            status,details=self.status(row)
            if status=="blocked":
                mark(row,details)
                changed.append(row["id"])
                frontier.append(row["id"])
        while frontier:
            parent=frontier.popleft()
            for row in self.children.get(parent,()):
                if row.get("state")!="pending":
                    continue
                status,details=self.status(row)
                if status=="blocked":
                    mark(row,details)
                    changed.append(row["id"])
                    frontier.append(row["id"])
        return changed

    def descendants(self,root,mark):
        """Explicit failure propagation through pending descendants only."""
        changed=[]
        frontier=deque([root])
        while frontier:
            parent=frontier.popleft()
            for row in self.children.get(parent,()):
                if row.get("state")!="pending":
                    continue
                mark(row)
                changed.append(row["id"])
                frontier.append(row["id"])
        return changed
