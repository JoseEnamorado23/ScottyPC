# ScottyPC: reglas para Claude Code

## Idioma
Responde siempre en español: mensajes, informes, comentarios y mensajes de commit.

## Proyecto
- Algoritmo prescriptivo propio, **Scotty PC**: PC con bootstrap → modelo causal estructural → contrafactuales → prescripción por mínima intervención.
- Autor: Jose (José Manuel Enamorado Díaz), UCC Montería. Asesor: William Segundo Hoyos.
- Un portal web (otro repo, `C:\Users\PC\Desktop\portal-prescriptivo`) consume `pcapp_nucleo` y los artefactos `.scotty`.
- **Una sola copia del algoritmo.** Toda la lógica de decisión vive en `pc-app/nucleo/src/pcapp_nucleo`. La app (Tauri + React), el sidecar (`pcapp_servidor`) y la CLI la llaman desde ahí. No dupliques lógica.
- Documentos clave:
  - `docs/artefacto.md`, con la tabla "Comportamiento por formato";
  - `docs/entrenar_sin_interfaz.md`;
  - `docs/diagnostico_v07.md`;
  - `DATOS.md`;
  - el README de `pc-app/datasets_sinteticos/banco_v07/`.

## Compatibilidad (no negociable)
- Los artefactos de formato 1, 2 y 3 deben cargar, verificar el golden y prescribir **exactamente igual** que en v0.6.2. Los cambios de comportamiento solo aplican al formato más nuevo.
- La prueba de compatibilidad de formatos y la de equivalencia app↔CLI tienen que seguir en verde.

## Recursos del PC (poca RAM)
- **No toques Docker.** Lo usa la sesión del portal. Antes de una corrida pesada, revisa la memoria libre y si Docker está corriendo. Si lo está, avísame y espera.
- Una corrida pesada a la vez.
- Las corridas largas (banco, DropOut completo) se lanzan con los resultados a archivo, y avisas cuánto van a tardar.

## Datos
- Los datos reales están en `C:\Users\PC\Desktop\DatosWeb`, **fuera del repo**. Nunca los copies al repo ni generes `.scotty` con datos reales dentro de él.
- Si llegaran datos de la UCC, nunca entran a ningún repo ni a CI.
- Hook de pre-commit activo (`core.hooksPath = .githooks`): bloquea datos fuera de las carpetas permitidas (`.githooks/datos_permitidos.txt`) y archivos de más de 5 MB. **No uses `--no-verify`.**

## Git
- Commits **solo cuando yo los pida**. **El push lo hago yo.** No crees tags sin que te lo pida.
- Commits separados por sección. En cada commit, la suite rápida en verde. Las pruebas `-m lento` (compatibilidad y equivalencia) y el banco, una vez al cerrar la fase.
- **No toques `docs/pendientes.md`.** Tiene cambios míos sin commitear.
- No apruebes las anotaciones reales en `pc-app/nucleo/tests/detectores/reales/*.json`. Las reviso yo.

## Cómo trabajar sin detenerte de más
- **Detente y pregúntame solo si:**
  - el cambio rompe la compatibilidad de un formato existente;
  - hay datos reales en juego;
  - hay que tocar Docker o el repo del portal;
  - es algo irreversible (borrar, reescribir el historial);
  - lo que encuentras contradice lo que te pedí.
- **Para todo lo demás,** decide con un criterio razonable y justificado, anótalo y sigue. Junta las preguntas y las decisiones tomadas en el **informe final**.
- **No asumas:** cita el archivo y la función. Si algo no se puede verificar, dilo.
- **Sin sobreajuste:** los valores por defecto se validan con el banco completo, no con un solo dataset.

## Informe final de cada tarea
1. Qué cambió, por archivo.
2. Qué se probó y el resultado, con los conteos.
3. Las decisiones que tomaste y por qué.
4. Lo pendiente y las preguntas para mí.
5. Los commits propuestos, sin hacerlos salvo que te los haya pedido.
