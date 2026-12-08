# Granada Engine — Granada: desarrollar el motor sin usarlo

**Source 03/07 · v2.0 · 8 de diciembre de 2026.**  
**Repositorio dueño:** [michels-lab/granada](https://github.com/michels-lab/granada).  
**Corte de referencia main:** `c3d5182cadb6c2c4b1588010189389fbd17f6d65`.  
**Autoridad transversal:** [michels-lab/Michel-Software-Standards](https://github.com/michels-lab/Michel-Software-Standards), `5b2dc9edf63f615755dd190965491a6342a2f515`.  
**Uso:** guía durable; verificar autoridad y HEAD vivos. Las entradas históricas no son órdenes ni evidencia nueva.
**Candidato consultado (no integrado por inferencia):** PR #1 `d0c744357253590c7f511ba7b3cb116c819a7e2c`.

## Campaña propuesta dentro del hold

| Frente | Entrega verificable | No confundir con |
|---|---|---|
| A autoridad/claims | reconciliar snapshot maestro, lease/fencing, source bookends, handoff | claim real cuando fixture pasa |
| B ledger/queue | dependencia, dedup, prioridad, crash y cuarentena | dispatch o producción |
| C supervisor | normalizar observaciones, distinguir manual/live/unknown, quota groups | proveedor verificado por nombre |
| D revisión/paquetes | contrato exacto, digest y blobs, diff sin extras, tests negativos | código revisado funcionalmente por sintaxis |
| E dashboard | evidencia real de estados, controles limitados, errores, límites | demo o UI sin runtime |
| F laboratorio | plan de captura read-only, receipt autenticado, validación independiente y aceptación controlada | autorización de despliegue |

Antes de tocar el PR #1, inspeccionar su dueño y el diff actualizado; integrar/converger dentro de scope acordado, no crear otro engine. Una campaña del propietario puede usar asistentes GitHub/Orca autorizados pero no el motor experimental. No iniciar el runner de recuperación ni procesos live por defecto. Trabajar con fixtures y pruebas offline, documentar siguiente gate del laboratorio; si acceso físico falta, no fabricar ejecución. Mantener 4/12 mientras no se cierre un hito completo. Ningún commit, paquete ni aumento de número de tests suma un hito por sí solo.## Contrato común de ejecución (no sustituye al repositorio dueño)

1. Abrir `AGENTS.md` si existe, README, decisiones del dueño, instrucciones de subdirectorios, bitácora y progreso local. Consultar el Main Repo: `GLOBAL_RULES.md`, `APP_REGISTRY.md`, `AUDIT_STATUS.md`, `reports/ACTION_QUEUE.md`, `docs/GOVERNANCE_AND_REPORTING.md`, `docs/AGENT_OPERATING_PROTOCOL.md` y los estándares pertinentes. No importar archivos de implementación de otra app.
2. Fijar SHA de main y del objetivo, inspeccionar PR, diferencias, claims/handoffs y trabajos vivos; distinguir una rama candidata, un tag estable, un informe histórico y una ejecución real. Si cambió HEAD, volver a revisar solo las dependencias afectadas.
3. Seleccionar un flujo completo de alto impacto o normalmente 3–6 entregables sustanciales. Establecer superficies, contratos, criterios de aceptación, riesgos, pruebas, recursos y dueño de cada paquete. Priorizar P0 y convergencia. Si hay >12 PR abiertos, >8 de implementación o >3 líneas funcionales independientes, congelar nuevas ramas no críticas y converger según el protocolo maestro.
4. Implementar sobre ramas/worktrees independientes, usar herramientas existentes y comprobar la regresión que reproduce el fallo original. No reducir requisitos ni borrar datos para lograr verde. Evitar gastos, servicios y operaciones reales no autorizadas. Durante CI pendiente trabajar en otro paquete elegible que no choque con archivos ni recursos ocupados. Tras dos intentos equivalentes sin avance, cambiar estrategia y registrar causa.
5. Validar SHA exacto, pruebas negativas, integración y evidencias aplicables; registrar por separado estado fuente, CI, ejecución real, integración, distribución y aceptación física. No confundir un informe o commit con avance funcional. No afirmar agentes lanzados si solo se usaron roles de revisión mental o pruebas deterministas.
6. Cerrar con bitácora, evidencia, próximo punto de entrada, bloqueos y ruta global X/Y (cuando existe métrica válida). Para proyectos de investigación usar hitos por línea, no porcentaje inventado de tesis. Sincronizar reporte maestro si aplica, preservando cambios de otros agentes; si no se confirma main central, declarar MASTER_SYNC_BLOCKED y SHA/reentrada. La operación termina cuando se agota trabajo útil seguro o existe un límite real, no por un cronómetro ni una microentrega. No prometer ejecución de fondo no verificada.

## Referencias verificables

- [README.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/README.md) · [README.md](https://github.com/michels-lab/granada/blob/main/README.md) (consulta viva)
- [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/ROADMAP.md) · [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/main/docs/ROADMAP.md) (consulta viva)
- [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) · [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/main/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) (consulta viva)

- [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/GLOBAL_RULES.md) · [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/GLOBAL_RULES.md) (consulta viva)
- [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) · [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) (consulta viva)
- [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/PROJECT_PROGRESS_STANDARD.md) · [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/PROJECT_PROGRESS_STANDARD.md) (consulta viva)
- [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) · [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) (consulta viva)

- [docs/PROJECT_PROGRESS.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/PROJECT_PROGRESS.md) (candidato)
- [docs/SUPERVISOR.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/SUPERVISOR.md) (candidato)
- [docs/LEDGER.md](https://github.com/michels-lab/granada/blob/bdb02ab33ce6cd382b9e419d39dcc0703151c77a/docs/LEDGER.md) (candidato histórico)
