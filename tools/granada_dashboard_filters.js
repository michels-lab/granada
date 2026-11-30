const states = ["pending", "running", "done", "blocked", "failed", "cancelled"];

function filterTasks(tasks, filters = {}) {
  const {repository, state, query = ""} = filters || {};
  const needle = query.trim().toLowerCase();
  return tasks.filter(task => {
    if (repository && task.repository !== repository) return false;
    if (state && task.state !== state) return false;
    if (!needle) return true;
    const values = [task.id, task.title, task.repository, task.model, task.provider,
      task.native_target, task.authorized_targets, task.authorizedTargets].flat();
    return values.some(value => value != null && String(value).toLowerCase().includes(needle));
  });
}

function summarizeStates(tasks) {
  const counts = Object.fromEntries(states.map(state => [state, 0]));
  for (const task of tasks) {
    if (states.includes(task.state)) counts[task.state]++;
  }
  return {...counts, total: tasks.length};
}

const GranadaDashboardFilters = {filterTasks, summarizeStates};
if (typeof module !== "undefined" && module.exports) module.exports = GranadaDashboardFilters;
if (typeof window !== "undefined") window.GranadaDashboardFilters = GranadaDashboardFilters;
