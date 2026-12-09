# Granada Engine — Requisitos del propietario

**Source 02/07 · v2.0 · 8 de diciembre de 2026.**  
**Repositorio dueño:** [michels-lab/granada](https://github.com/michels-lab/granada).  
**Corte de referencia main:** `c3d5182cadb6c2c4b1588010189389fbd17f6d65`.  
**Autoridad transversal:** [michels-lab/Michel-Software-Standards](https://github.com/michels-lab/Michel-Software-Standards), `5b2dc9edf63f615755dd190965491a6342a2f515`.  
**Uso:** guía durable; verificar autoridad y HEAD vivos. Las entradas históricas no son órdenes ni evidencia nueva.
**Candidato consultado (no integrado por inferencia):** PR #1 `d0c744357253590c7f511ba7b3cb116c819a7e2c`.

## Operación deseada

Agentes disponibles sin gastos adicionales, trabajo sostenido sobre tareas reales elegibles, visibilidad de modelos/tareas/PR y progreso, continuidad al agotar cuota o fallar provider. El supervisor determinista no debe inventar disponibilidad, resets de cuota ni recibos. Grok y demás proveedores pueden quedar agotados; usar solo alternativas realmente configuradas y con costo adicional cero confirmado. Ollama local Qwen 3.5 4B como opción inicial histórica, no requisito de modelo nuevo ni descarga automática. Inventariar memoria y capacidad antes de admitir; umbrales históricos 6144 MB local y 1024 MB coordinación no garantizan rendimiento. No exponer Ollama a Internet.

## Prioridad actual

Engine no está listo: **hold de producción y de autodesarrollo**, sin activar tareas/schedulers. Lab como host único según supervisor candidato; portátil cliente/reserva; validar máquinas, alias, rutas, runtime y cuotas por observación real. No equiparar UI abierta de Orca con worker vivo o terminado. Preservar sesiones manuales y procesos de OpenFOAM. No matar Python globalmente, no abrir ventanas repetidamente, no reiniciar procesos antiguos sin consentimiento. Si se pierde control, modo seguro y cuarentena.

## Monitor

Debe mostrar avance real: tareas, repo, prioridad, proveedor/modelo cuando observado, sesiones, logs acotados, diff/candidato y razón de bloqueo. Diferenciar capacidad declarada, reserva, ejecución, verificación y PR. Tokens de generación, CPU/RAM remotos, capturas completas o progreso semántico no se inventan. Loopback, token de sesión, Host y operaciones limitadas; no servidor público ni compartir URL. Pause/resume del candidato son solicitudes a inbox, no prueba de que el motor ejecutó. No añadir botones que lancen producción mientras haya hold. No Developer Edition: la UI de monitor es el producto, no un twin.

## Resultado final

Runtime estable con admisión exclusiva, reintentos limitados, recuperación de crash, priorización/dependencias, evaluación de proveedor, receipt verificable, pruebas independientes, control real y auditoría. Cada tarea debe entregar código/candidato y pruebas pertinentes, no contar una respuesta de modelo como final. Release estable y activación explícita solo tras aceptación independiente.

## Referencias verificables

- [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/CLUSTER.md) · [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/main/docs/CLUSTER.md) (consulta viva)
- [docs/GRANADA_DASHBOARD.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/GRANADA_DASHBOARD.md) · [docs/GRANADA_DASHBOARD.md](https://github.com/michels-lab/granada/blob/main/docs/GRANADA_DASHBOARD.md) (consulta viva)
- [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) · [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/main/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) (consulta viva)

- [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/GLOBAL_RULES.md) · [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/GLOBAL_RULES.md) (consulta viva)
- [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) · [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) (consulta viva)
- [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/PROJECT_PROGRESS_STANDARD.md) · [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/PROJECT_PROGRESS_STANDARD.md) (consulta viva)
- [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) · [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) (consulta viva)

- [docs/PROJECT_PROGRESS.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/PROJECT_PROGRESS.md) (candidato)
- [docs/SUPERVISOR.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/SUPERVISOR.md) (candidato)
- [docs/LEDGER.md](https://github.com/michels-lab/granada/blob/bdb02ab33ce6cd382b9e419d39dcc0703151c77a/docs/LEDGER.md) (candidato histórico)
