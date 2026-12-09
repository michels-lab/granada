# Granada Engine — QA, seguridad y salida a producción

**Source 05/07 · v2.0 · 8 de diciembre de 2026.**  
**Repositorio dueño:** [michels-lab/granada](https://github.com/michels-lab/granada).  
**Corte de referencia main:** `c3d5182cadb6c2c4b1588010189389fbd17f6d65`.  
**Autoridad transversal:** [michels-lab/Michel-Software-Standards](https://github.com/michels-lab/Michel-Software-Standards), `5b2dc9edf63f615755dd190965491a6342a2f515`.  
**Uso:** guía durable; verificar autoridad y HEAD vivos. Las entradas históricas no son órdenes ni evidencia nueva.
**Candidato consultado (no integrado por inferencia):** PR #1 `d0c744357253590c7f511ba7b3cb116c819a7e2c`.

## Checks mínimos offline

En checkout independiente de código, sin iniciar daemon: `python -B -m unittest discover -s tools -p "test_granada*.py" -v`. Consultar matrix real de PR (Windows/Linux Python 3.12/3.14 en candidato); no afirmar ejecución por el comando en esta fuente. Tests observados: engine, cluster/cluster_cycle, master_bridge, recovery, dashboard, quiet_process, native_worker, heartbeat_incident. Buscar suites nuevas en el head efectivo, no solo listado main.

| Gate | Casos negativos requeridos |
|---|---|
| Queue/ledger | duplicado repo/título, ciclo, padre fallido, stale revision, escritura interrumpida, queue legacy |
| Lease/host | expirado/quarantine, token antiguo, alias/capacidad, host desconocido, reloj retrocede, release sin exit |
| Authority | main cambia entre bookends, claim ajeno, handoff incompleto, credencial redactada, source SHA incorrecto |
| Supervisor | inventario parcial/manual incompleto, provider agotado, group hold, receipt ambiguo, dispatch fuera de alcance |
| Worker/paquete | archivo extra, base/blob incorrecto, ruta colisiona, path traversal, verificación no aplicable, crash, procesos sobrevivientes |
| UI | stale snapshot, bounded tail, token/Host incorrecto, POST no permitido salvo inbox exacto candidato, polling tras error, loopback |
| Windows | flags CREATE_NO_WINDOW, process group/detached, instance lock, no restart automático, cero consola storm observado en prueba física separada |

## Secuencia final

1. Exact head CI y matriz independiente, verificar logs/resultados.
2. Evidencia física del host autorizado en modo observación: identidad runtime/versión, inventario completo y scopes; no usar comando mutante. Captura redacted, sin subir rutas ni secretos.
3. Autoridad real y recibos autenticados: claim conflict, ledger recovery, no doble worker ni takeover; validar límites de proveedor y costo. Probar tareas controladas solo cuando dueño levante hold para esa prueba.
4. Candidato integrado y revisión independiente, dashboard visible/operable, parada, recuperación, recurso y seguridad. Validar no auto-target ni release accidental.
5. Release estable y corte a producción explícitamente autorizados; no RC, no activar por CI verde. Si faltan permisos de host/runtime o aceptación, mantener hold y documentar condición.

No confundir evidencia de migración ni pruebas locales sintéticas con CI exacta o producción. Los Sources solo orientan; no cambian ninguna bandera de hold.

## Referencias verificables

- [README.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/README.md) · [README.md](https://github.com/michels-lab/granada/blob/main/README.md) (consulta viva)
- [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/ROADMAP.md) · [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/main/docs/ROADMAP.md) (consulta viva)
- [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) · [docs/INCIDENT_WINDOWS_CONSOLE_STORM.md](https://github.com/michels-lab/granada/blob/main/docs/INCIDENT_WINDOWS_CONSOLE_STORM.md) (consulta viva)
- [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/CLUSTER.md) · [docs/CLUSTER.md](https://github.com/michels-lab/granada/blob/main/docs/CLUSTER.md) (consulta viva)

- [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/GLOBAL_RULES.md) · [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/GLOBAL_RULES.md) (consulta viva)
- [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) · [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) (consulta viva)
- [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/PROJECT_PROGRESS_STANDARD.md) · [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/PROJECT_PROGRESS_STANDARD.md) (consulta viva)
- [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) · [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) (consulta viva)

- [docs/PROJECT_PROGRESS.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/PROJECT_PROGRESS.md) (candidato)
- [docs/SUPERVISOR.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/SUPERVISOR.md) (candidato)
- [docs/LEDGER.md](https://github.com/michels-lab/granada/blob/bdb02ab33ce6cd382b9e419d39dcc0703151c77a/docs/LEDGER.md) (candidato histórico)
