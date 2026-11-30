const { test } = require("node:test");
const assert = require("node:assert/strict");
const { filterTasks, summarizeStates } = require("./granada_dashboard_filters");
const foam = {id: "150", repository: "michels-lab/FoamLens", title: "Mesh auditor", state: "pending",
  provider: "ollama", model: "qwen", native_target: "tools/checkmesh.js"};
const life = {id: "139", repository: "michels-lab/michel-s-life", state: "pending"};
const tasks = [foam, life];
test("repository and state filters require exact matches", () => {
  assert.deepEqual(filterTasks(tasks, {repository: "Foam"}), []);
  assert.deepEqual(filterTasks(tasks, {state: "pend"}), []);
  assert.deepEqual(filterTasks(tasks, {repository: foam.repository, state: "pending"}), [foam]);
});
test("search covers identifiers, titles, repositories, inference and targets", () => {
  for (const query of ["150", "MESH AU", "FOAMLENS", "QWEN", "OLLAMA", "CHECKMESH"]) {
    assert.deepEqual(filterTasks(tasks, {query}), [foam], query);
  }
  assert.deepEqual(filterTasks(tasks, {query: "absent"}), []);
});
test("unfiltered results preserve order and state counts include missing fields in total", () => {
  const result = filterTasks(tasks);
  assert.deepEqual(result, tasks);
  assert.notEqual(result, tasks);
  assert.deepEqual(summarizeStates([...tasks, {}]), {
    pending: 2, running: 0, done: 0, blocked: 0, failed: 0, cancelled: 0, total: 3});
});
