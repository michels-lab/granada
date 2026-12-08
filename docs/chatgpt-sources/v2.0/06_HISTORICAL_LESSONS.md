# Granada Engine — Historial e incidentes

**Source 06/07 · v2.0 · 8 de diciembre de 2026.**  
**Repositorio dueño:** [michels-lab/granada](https://github.com/michels-lab/granada).  
**Corte de referencia main:** `c3d5182cadb6c2c4b1588010189389fbd17f6d65`.  
**Autoridad transversal:** [michels-lab/Michel-Software-Standards](https://github.com/michels-lab/Michel-Software-Standards), `5b2dc9edf63f615755dd190965491a6342a2f515`.  
**Uso:** guía durable; verificar autoridad y HEAD vivos. Las entradas históricas no son órdenes ni evidencia nueva.
**Candidato consultado (no integrado por inferencia):** PR #1 `d0c744357253590c7f511ba7b3cb116c819a7e2c`.

| Incidente/decisión | Lección | Regresión o guard |
|---|---|---|
| Console storm Windows: operador reportó ~20 ventanas/s; terminar Python devolvió usabilidad | causa exacta padre/CLI no confirmada; no llamarlo malware | CREATE_NO_WINDOW en wrappers internos, modo safe, instance lock OS, polling bounded; físico pendiente |
| Orca agent_unconfigured o cuota agotada | instalado no equivale a autenticado/configurado/listo | inventory + preflight + costo confirmado; no repetir a ciegas |
| Cambios concurrentes laptop/lab | GUI no demuestra exclusividad | host/claim compartido, preservar worktrees y no force takeover |
| Migración desde estándares | copiar fuente no migra estado/autoridad | origen 72e1486b..., ledger de prueba no autoridad, CI fresh |
| Captura lab 8-dic: task-list exit 1, no master solicitado, ocho Runs y seis worker rows según reporte | scope incompleto, no declarar disponibilidad | IDs Run explícitos, bookends runtime, inventario completo, worker exit confirmado |
| CI Windows 3.14 fallo de nested lock citado por progreso | mutex reentrante incorrecto o doble adquisición | prueba exacta del path ya serializado; no extrapolar fix a otro SHA |
| Expiración de lease | no prueba exit ni autoriza failover | quarantine, token fencing, reconcile y clock checks |
| Paquete de código pasa sintaxis | no prueba comportamiento | verificador real e independiente, comparación diff exacta, QA funcional del repo dueño |

Mantener evidencia histórica con alcance. No relanzar campaña antigua para demostrar que existe; no arrancar loop para producir capturas. No inventar acción de supervisor o agente. Si un log reporta resultado pero no puede consultarse, atribuirlo al log, no marcar PASS propio. El host lab-only y hold reciente prevalecen sobre planes cluster anteriores. El número de pruebas antiguas cambia; verificar CI exacto.

## Referencias verificables

- [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) · [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/main/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) (consulta viva)
- [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/MIGRATION.md) · [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/main/docs/MIGRATION.md) (consulta viva)
- [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/CLUSTER.md) · [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/main/docs/CLUSTER.md) (consulta viva)
- [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/ROADMAP.md) · [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/main/docs/ROADMAP.md) (consulta viva)

- [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/GLOBAL_RULES.md) · [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/GLOBAL_RULES.md) (consulta viva)
- [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) · [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) (consulta viva)
- [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/PROJECT_PROGRESS_STANDARD.md) · [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/PROJECT_PROGRESS_STANDARD.md) (consulta viva)
- [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) · [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) (consulta viva)

- [docs/PROJECT_PROGRESS.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/PROJECT_PROGRESS.md) (candidato)
- [docs/SUPERVISOR.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/SUPERVISOR.md) (candidato)
- [docs/LEDGER.md](https://github.com/michels-lab/granada/blob/bdb02ab33ce6cd382b9e419d39dcc0703151c77a/docs/LEDGER.md) (candidato histórico)
