// Elecciones del proyecto (borrador) y decisiones resultantes calculadas por el núcleo.
import { useDebouncedValue } from "@mantine/hooks";
import { useEffect, useMemo } from "react";

import { useDecisionesGuardadas, useEsquema, usePrevisualizacion, useRevision } from "../api/consultas";
import { aplicarEdiciones, BORRADOR_VACIO, borradorDesdeGuardadas, eleccionEsquema, useBorrador } from "./borrador";

/** Retardo antes de pedir la previsualización tras un cambio de elección. */
export const RETARDO_PREVISUALIZACION_MS = 300;

export function useElecciones(id: string) {
  const revision = useRevision(id);
  const guardadas = useDecisionesGuardadas(id);
  const esquema = useEsquema(id);
  const { borrador, inicializar, elegir, editar } = useBorrador(id);
  // Si el esquema falla, la pantalla sigue funcionando solo con los hallazgos.
  const esquemaListo = !esquema.isPending;
  const columnasEsquema = useMemo(
    () => (esquema.data?.columnas ?? []).map((c) => c.nombre).filter((c) => c !== esquema.data?.objetivo),
    [esquema.data],
  );

  // Se inicializa una vez: desde las decisiones guardadas vigentes (con el tipo elegido de cada columna) o
  // vacío (todo sugerido).
  useEffect(() => {
    if (borrador || guardadas.isPending || guardadas.isError || !esquemaListo) return;
    inicializar(guardadas.data ? borradorDesdeGuardadas(guardadas.data, columnasEsquema) : BORRADOR_VACIO);
  }, [borrador, guardadas.isPending, guardadas.isError, guardadas.data, inicializar, esquemaListo, columnasEsquema]);

  const [elecciones] = useDebouncedValue(borrador?.elecciones ?? null, RETARDO_PREVISUALIZACION_MS);
  const previsualizacion = usePrevisualizacion(id, revision.isSuccess ? elecciones : null);

  const acciones = previsualizacion.data?.acciones_hallazgos ?? {};
  const pendientes = useMemo(
    () =>
      Object.entries(previsualizacion.data?.acciones_hallazgos ?? {})
        .filter(([hallazgo, accion]) => accion.requiere_confirmacion && !borrador?.confirmadas[hallazgo])
        .map(([hallazgo]) => hallazgo),
    [previsualizacion.data, borrador?.confirmadas],
  );
  /** Columnas cuyo tipo sugerido pregunta y todavía no tienen una elección explícita. */
  const pendientesEsquema = useMemo(
    () =>
      (esquema.data?.columnas ?? [])
        .filter((c) => c.pregunta && c.nombre !== esquema.data?.objetivo && !borrador?.confirmadas[eleccionEsquema(c.nombre)])
        .map((c) => c.nombre),
    [esquema.data, borrador?.confirmadas],
  );
  const decisiones = useMemo(
    () => (previsualizacion.data && borrador ? aplicarEdiciones(previsualizacion.data, borrador.ediciones) : null),
    [previsualizacion.data, borrador],
  );

  return {
    revision,
    guardadas,
    /** Tipo sugerido de cada columna (núcleo: pcapp_nucleo.esquema). */
    esquema,
    pendientesEsquema,
    borrador,
    elegir,
    editar,
    previsualizacion,
    /** Acción vigente, opciones y descripción de cada hallazgo (del núcleo). */
    acciones,
    /** Hallazgos que requieren confirmación y aún no se eligieron explícitamente. */
    pendientes,
    /** Decisiones del núcleo con las ediciones del usuario superpuestas. */
    decisiones,
  };
}
