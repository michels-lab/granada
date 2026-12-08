# Granada Engine — Contexto maestro y autoridad

**Source 00/07 · v2.0 · 8 de diciembre de 2026.**  
**Repositorio dueño:** [michels-lab/granada](https://github.com/michels-lab/granada).  
**Corte de referencia main:** `c3d5182cadb6c2c4b1588010189389fbd17f6d65`.  
**Autoridad transversal:** [michels-lab/Michel-Software-Standards](https://github.com/michels-lab/Michel-Software-Standards), `5b2dc9edf63f615755dd190965491a6342a2f515`.  
**Uso:** guía durable; verificar autoridad y HEAD vivos. Las entradas históricas no son órdenes ni evidencia nueva.
**Candidato consultado (no integrado por inferencia):** PR #1 `d0c744357253590c7f511ba7b3cb116c819a7e2c`.

Granada Engine es la plataforma autónoma de coordinación de desarrollo de Michel’s Lab, separada de Operación Granada (método de trabajo) y de Orca (runtime/orquestador previsto). El Main Repo sigue siendo autoridad sobre tareas, políticas, claims y progreso; una cola local no sustituye esa autoridad. No confundir sistema de gestión de proyectos con agente que escribe código.

## Decisión prioritaria: desarrollo, no producción

El PR #1 `granada/production-readiness-20261201` documenta la orden del 1-dic: no usar Granada Engine para desarrollarse a sí mismo ni para apps reales hasta aceptación final. Desarrollarlo por GitHub, Orca autorizado y Operación Granada. Leer/inspeccionar es permitido dentro de límites. No iniciar coordinador antiguo, recuperación de campañas, worker, scheduler ni despliegue automático por la frase «op granada». La versión main conserva reglas antiguas; el candidato y la orden del propietario no equivalen a código integrado. Consultar el PR y las decisiones actuales antes de usar cualquier comando con efectos.

El diseño previo contemplaba tres nodos; `docs/SUPERVISOR.md` del candidato fija laboratorio como único host de ejecución, EliteBook como cliente/reserva. No iniciar home/EliteBook como workers por la documentación de cluster histórica. No asumir que hay tres máquinas activas. Mantener alternativas futuras como diseño condicionado, no autorización.

## Corte documental 8-dic

Main `c3d5182cadb6c2c4b1588010189389fbd17f6d65`; PR #1 observado en `d0c744357253590c7f511ba7b3cb116c819a7e2c`. El progreso del candidato indica 4/12 (33%) sin nuevo hito por paquetes revisados. Registra CI anterior 4/4 para `afa28b33`; nueva matriz pendiente en el corte leído. No declarar producción, release o CI del HEAD posterior. No se ejecutaron workers al preparar Sources. README histórico describe proyecto privado, pero la visibilidad debe verificarse en API antes de archivar; no volcar capturas reales ni rutas privadas al repo.

## Referencias verificables

- [README.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/README.md) · [README.md](https://github.com/michels-lab/granada/blob/main/README.md) (consulta viva)
- [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/MIGRATION.md) · [docs/MIGRATION.md](https://github.com/michels-lab/granada/blob/main/docs/MIGRATION.md) (consulta viva)
- [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/c3d5182cadb6c2c4b1588010189389fbd17f6d65/docs/ROADMAP.md) · [docs/ROADMAP.md](https://github.com/michels-lab/granada/blob/main/docs/ROADMAP.md) (consulta viva)

- [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/GLOBAL_RULES.md) · [GLOBAL_RULES.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/GLOBAL_RULES.md) (consulta viva)
- [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) · [standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/GRANADA_CONTINUOUS_BLOCK_PROTOCOL.md) (consulta viva)
- [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/PROJECT_PROGRESS_STANDARD.md) · [standards/PROJECT_PROGRESS_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/PROJECT_PROGRESS_STANDARD.md) (consulta viva)
- [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/5b2dc9edf63f615755dd190965491a6342a2f515/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) · [standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md](https://github.com/michels-lab/Michel-Software-Standards/blob/main/standards/AGENT_RECURRENCE_PREVENTION_STANDARD.md) (consulta viva)

- [docs/PROJECT_PROGRESS.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/PROJECT_PROGRESS.md) (candidato)
- [docs/SUPERVISOR.md](https://github.com/michels-lab/granada/blob/d0c744357253590c7f511ba7b3cb116c819a7e2c/docs/SUPERVISOR.md) (candidato)
- [docs/LEDGER.md](https://github.com/michels-lab/granada/blob/bdb02ab33ce6cd382b9e419d39dcc0703151c77a/docs/LEDGER.md) (candidato histórico)
