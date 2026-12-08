# Granada Engine — Agentes, admisión y continuidad

**Source 04/07 · v2.0 · 8 de diciembre de 2026.**  
**Repositorio dueño:** [michels-lab/granada](https://github.com/michels-lab/granada).  
**Corte de referencia main:** `c3d5182cadb6c2c4b1588010189389fbd17f6d65`.  
**Autoridad transversal:** [michels-lab/Michel-Software-Standards](https://github.com/michels-lab/Michel-Software-Standards), `5b2dc9edf63f615755dd190965491a6342a2f515`.  
**Uso:** guía durable; verificar autoridad y HEAD vivos. Las entradas históricas no son órdenes ni evidencia nueva.
**Candidato consultado (no integrado por inferencia):** PR #1 `d0c744357253590c7f511ba7b3cb116c819a7e2c`.

## Autoridad y límites

Main Repo: tareas, owners, claims/handoffs, decisiones, prioridades y repos permitidos. Engine: cola/estado local, worktrees y evidencia. Orca: runtime real observado, identidad, host, sesión, procesos y recibos; no inferir contrato nativo de un JSON sintético. Candidato del supervisor usa snapshot normalizado schema 1, no esquema Orca. Verificar el contrato de versión del runtime antes de adaptar un endpoint. No utilizar credenciales ni cuotas sin autorización.

Candidato: `supervisor-preview --snapshot` devuelve `dispatch_allowed:false`; exit 0 solo evalúa política. Freshness offset-aware (límite documentado 300 s), source/bookends completos, identidad runtime, inventario manual y workers, grupos de cuota y costo verificado. Grok, Antigravity, Codex, OpenCode, Copilot, Kiro, Vibe, Ollama son orden candidato, no disponibilidad actual. Un grupo agotado/billing-held bloquea incluso otro modelo del mismo grupo; requiere readiness nueva. Inventario incompleto, lost/unknown worker, task-list fallida, sesión manual ambigua o receipt contradictorio: HOLD/preserve. No tomar silencio como exit confirmado.

El worker que pierde heartbeat no puede liberar claim automáticamente. Captura de estado no equivale a dueño de tarea, ni lease expirado prueba que no está escribiendo. Reconciliar registros maestro y local con SHA exacto, token y prueba de salida, nunca borrar lock ajeno. Mantener `repo + worktree + target files` exclusivo y distinguir host ejecución/inferencia. Respetar exclusiones candidatas Granada y LouderMe del planner. Supervisor no lanza, solo propone coordinador en preview. El operador aprueba contratos y límites, agente trabaja candidato, verificador independiente coteja diff/CI, dueño integra. Si falta capacidad, mostrar motivo y elegir otro repo permitido, no provocar busy loop.

## Handoff mínimo

ID, repo, base/branch/head, contrato y digest, claim/lease (no token en logs compartidos), worker/runtime identidad redactada, timestamps, diff de rutas, verificador/run/result, status terminal y prueba de exit, bloqueos/reentrada. Prohibido publicar raw logs, endpoints privados o tokens. La decisión de uso final permanece con el dueño.

## Referencias verificables

- [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/CLUSTER.md) · [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/main/docs/CLUSTER.md) (consulta viva)
- [docs/GRANADA_DASHBOARD.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/GRANADA_DASHBOARD.md) · [docs/GRANADA_DASHBOARD.md](https://github.com/michels-lab/granada/blob/main/docs/GRANADA_DASHBOARD.md) (consulta viva)
- [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/MIGRATION.md) · [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/main/docs/MIGRATION.md) (consulta viva)

- [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/GLOBAL_RULES.md) · [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/GLOBAL_RULES.md) (consulta viva)
- [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) · [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) (consulta viva)
- [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/PROJECT_PROGRESS_STANDARD.md) · [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/PROJECT_PROGRESS_STANDARD.md) (consulta viva)
- [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) · [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) (consulta viva)

- [docs/PROJECT_PROGRESS.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/PROJECT_PROGRESS.md) (candidato)
- [docs/SUPERVISOR.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/SUPERVISOR.md) (candidato)
- [docs/LEDGER.md](https://github.com/michels-lab/granada/blob/bdb02ab33ce6cd382b9e419d39dcc0703151c77a/docs/LEDGER.md) (candidato histórico)
