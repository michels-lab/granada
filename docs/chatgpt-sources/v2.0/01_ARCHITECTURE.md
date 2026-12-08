# Granada Engine — Arquitectura del coordinador y estado

**Source 01/07 · v2.0 · 8 de diciembre de 2026.**  
**Repositorio dueño:** [michels-lab/granada](https://github.com/michels-lab/granada).  
**Corte de referencia main:** `c3d5182cadb6c2c4b1588010189389fbd17f6d65`.  
**Autoridad transversal:** [michels-lab/Michel-Software-Standards](https://github.com/michels-lab/Michel-Software-Standards), `5b2dc9edf63f615755dd190965491a6342a2f515`.  
**Uso:** guía durable; verificar autoridad y HEAD vivos. Las entradas históricas no son órdenes ni evidencia nueva.
**Candidato consultado (no integrado por inferencia):** PR #1 `d0c744357253590c7f511ba7b3cb116c819a7e2c`.

## Módulos observados en main

| Ruta `tools/` | Responsabilidad |
|---|---|
| `granada.py`, `granada_engine/cli.py` | CLI local; status, pause/resume/start/stop históricos, gates vigentes antes de efectos |
| `granada_engine/engine.py`, `queue.py`, `dispatch.py` | bucle, tareas, reserva/dispatch; no confundir queue ready con permiso de ejecución |
| `config.py`, `resources.py`, `providers.py` | configuración, memoria, proveedores; ninguna credencial en Git |
| `sessions.py`, `store.py`, `progress.py` | sesiones, locks, estado atómico, journals, progreso |
| `master_bridge.py`, `cluster.py`, `cluster_cycle.py` | autoridad, host/claims, ciclo y reconciliación |
| `quiet_process.py`, `recovery.py` | flags Windows, recuperación sin doble worker |
| `granada_dashboard.py`, `granada_dashboard.html` | monitor local, límites y lectura de evidencia |
| `granada_native_worker.py`, `orca_worktree.py`, `granada_worker.py` | ejecución/candidatos históricos, aislamiento |
| `manage_task_claims.py`, `manage_task_handoffs.py` | herramientas importadas, no ledger maestro alternativo |

## Flujo candidato (no integrado al main por inferencia)

`docs/LEDGER.md` define tareas id/repository/priority/dependencies/fingerprint, lock OS y escritura atómica; revisión para evitar sobrescribir snapshot obsoleto. Cola durable recibe únicamente ready tasks por `ledger promote` sin dispatch; `ledger sync` refleja terminales una sola vez. Fallo/cancel de padre bloquea dependientes. Fingerprint repo+título normalizado evita duplicados simples; no es un detector semántico perfecto. Locks en orden ledger→queue. Conflicto de identidad o filas legacy sin marca requieren revisión, no adopción silenciosa.

Lease único, TTL limitado, worker/host/capacidad, token fencing en renew/release/finish. Expiración **cuarentena**, no permite retry/takeover; una hora incorrecta o ID reutilizado no invalida la obligación de probar salida. Repo ocupado es scope exclusivo, no impedir otro independiente. Lease local no equivale a claim remoto. Tracked dispatch fail-closed si puente o prueba de autoridad no es completa. Paquetes revisados schema-2 (candidato) ligan digest, base y blobs previos, hasta seis archivos JS/Python/JSON, validación sintáctica, handoff externo; sintaxis no es QA funcional ni permiso de merge.

## Separación de planos

Plano control local determinista, supervisor preview que nunca despacha, monitor y Orca runtime. Observación (status/worker list) no es mutación; captura parcial no es readiness. Una intención no resuelta queda durable hasta recibo autenticado de rechazo sin efecto o exit+reconciliación; timeout no libera. Worktree aislado protege fuente y entorno activo. No hot-replace proceso en ejecución. En el repositorio histórico se importó fuente y reportes selectivos, no config, live state ni secretos. Preservar origen y no llamar a antiguas pruebas fresh QA.

## Referencias verificables

- [README.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/README.md) · [README.md](https://github.com/michels-lab/granada/blob/main/README.md) (consulta viva)
- [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/MIGRATION.md) · [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/main/docs/MIGRATION.md) (consulta viva)
- [tools/granada_engine/cli.py](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/tools/granada_engine/cli.py) · [tools/granada_engine/cli.py](https://github.com/michels-lab/granada/blob/main/tools/granada_engine/cli.py) (consulta viva)
- [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/CLUSTER.md) · [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/main/docs/CLUSTER.md) (consulta viva)

- [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/GLOBAL_RULES.md) · [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/GLOBAL_RULES.md) (consulta viva)
- [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) · [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) (consulta viva)
- [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/PROJECT_PROGRESS_STANDARD.md) · [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/PROJECT_PROGRESS_STANDARD.md) (consulta viva)
- [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) · [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) (consulta viva)

- [docs/PROJECT_PROGRESS.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/PROJECT_PROGRESS.md) (candidato)
- [docs/SUPERVISOR.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/SUPERVISOR.md) (candidato)
- [docs/LEDGER.md](https://github.com/michels-lab/granada/blob/bdb02ab33ce6cd382b9e419d39dcc0703151c77a/docs/LEDGER.md) (candidato histórico)
