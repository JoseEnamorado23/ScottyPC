// Borrador por proyecto de lo que el usuario elige antes de guardar: la acción
// de cada hallazgo (y si la confirmó) y las ediciones de valores concretos.
// Las decisiones las calcula siempre el núcleo (POST .../decisiones/previsualizar);
// aquí solo se superponen los valores editados (orden, grupos, conversiones).
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import type { Esquemas } from "../api/cliente";

type Decisiones = Esquemas["DecisionesUsuario"];
type Conversion = Esquemas["ConversionUnidades"];
type Conocimiento = Esquemas["ConocimientoPrevio"];

/** Los campos numéricos admiten texto mientras se editan: el servidor los valida (422 por campo). */
export type ConversionEditada = Pick<Conversion, "condicion"> & {
  umbral: number | string;
  restar: number | string;
  multiplicar: number | string;
};

export interface Ediciones {
  ordenes: Record<string, unknown[]>;
  grupos: Record<string, Record<string, number>>;
  conversiones: Record<string, ConversionEditada>;
  /** Conocimiento previo para PC (v0.7): la app edita los inmutables y conserva las aristas guardadas. */
  conocimiento?: Conocimiento;
}

const CONOCIMIENTO_VACIO: Conocimiento = { inmutables: [], prohibidas: [], obligatorias: [] };

/** El conocimiento previo con otros inmutables (las aristas prohibidas u obligatorias se conservan). */
export function conInmutables(ediciones: Ediciones, inmutables: string[]): Ediciones {
  return { ...ediciones, conocimiento: { ...CONOCIMIENTO_VACIO, ...ediciones.conocimiento, inmutables } };
}

export interface Borrador {
  /** Identificador del hallazgo → acción elegida. Sin entrada = sugerida. */
  elecciones: Record<string, string>;
  /** Hallazgos cuya acción el usuario eligió explícitamente. */
  confirmadas: Record<string, boolean>;
  ediciones: Ediciones;
}

/** Identificador de la elección que marca (o quita) una columna como ordinal sin que haya un hallazgo. */
export const marcaOrdinal = (columna: string) => `ordinal_manual:${columna}`;

/** Identificador de la elección del tipo de una columna (esquema sugerido): su valor es el tratamiento. */
export const eleccionEsquema = (columna: string) => `esquema:${columna}`;

/** Tratamiento que unas decisiones guardadas dan a una columna (para restituir la elección al reabrir). */
export function tratamientoGuardado(decisiones: Decisiones, columna: string): string | null {
  if (decisiones.columnas_excluidas.includes(columna)) return "excluir";
  if (decisiones.columnas_fecha_disponibles.includes(columna)) return "fecha";
  const codificacion = decisiones.codificaciones[columna];
  if (!codificacion) return "numerica";
  if (codificacion.tipo === "agrupacion") return null; // variantes de escritura o grupos editados: se conservan
  return codificacion.tipo;
}

export const BORRADOR_VACIO: Borrador = {
  elecciones: {},
  confirmadas: {},
  ediciones: { ordenes: {}, grupos: {}, conversiones: {} },
};

/**
 * Borrador a partir de decisiones ya guardadas: todo queda confirmado y editado como estaba. Con `columnas`
 * (las del esquema, sin el objetivo) también se restituye el tipo elegido de cada columna.
 */
export function borradorDesdeGuardadas(decisiones: Decisiones, columnas: string[] = []): Borrador {
  const elecciones: Record<string, string> = {};
  const confirmadas: Record<string, boolean> = {};
  for (const [id, accion] of Object.entries(decisiones.acciones_hallazgos)) {
    elecciones[id] = accion.accion;
    confirmadas[id] = true;
  }
  const ediciones: Ediciones = { ordenes: {}, grupos: {}, conversiones: {} };
  for (const [columna, codificacion] of Object.entries(decisiones.codificaciones)) {
    if (codificacion.tipo === "ordinal" && codificacion.orden) {
      ediciones.ordenes[columna] = codificacion.orden;
      // Una ordinal que ningún hallazgo propone se marcó a mano: la marca se restituye al reabrir.
      const deHallazgo = [`posible_variable_ordinal:${columna}`, `variable_categorica:${columna}`].some(
        (id) => id in decisiones.acciones_hallazgos,
      );
      if (!deHallazgo) {
        elecciones[marcaOrdinal(columna)] = "marcar";
        confirmadas[marcaOrdinal(columna)] = true;
      }
    }
    if (codificacion.tipo === "agrupacion" && codificacion.grupos) ediciones.grupos[columna] = codificacion.grupos as Record<string, number>;
  }
  for (const columna of columnas) {
    const tratamiento = tratamientoGuardado(decisiones, columna);
    if (tratamiento) {
      elecciones[eleccionEsquema(columna)] = tratamiento;
      confirmadas[eleccionEsquema(columna)] = true;
    }
  }
  for (const c of decisiones.conversiones) {
    ediciones.conversiones[c.columna] = { condicion: c.condicion, umbral: c.umbral, restar: c.restar, multiplicar: c.multiplicar };
  }
  if (decisiones.conocimiento_previo) ediciones.conocimiento = decisiones.conocimiento_previo;
  return { elecciones, confirmadas, ediciones };
}

/**
 * Texto numérico a número: admite coma decimal y fracciones («5/9»). Si no es un
 * número se devuelve el texto tal cual para que el servidor lo rechace en su campo.
 */
export function comoNumero(valor: number | string): number | string {
  if (typeof valor === "number") return valor;
  const texto = valor.trim().replace(",", ".");
  const fraccion = /^(-?\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/.exec(texto);
  if (fraccion && Number(fraccion[2]) !== 0) return Number(fraccion[1]) / Number(fraccion[2]);
  return texto !== "" && Number.isFinite(Number(texto)) ? Number(texto) : valor;
}

/** Superpone las ediciones a las decisiones calculadas por el núcleo (solo donde siguen aplicando). */
export function aplicarEdiciones(base: Decisiones, ediciones: Ediciones): Decisiones {
  const codificaciones = { ...base.codificaciones };
  for (const [columna, codificacion] of Object.entries(codificaciones)) {
    if (codificacion.tipo === "ordinal" && ediciones.ordenes[columna]) {
      codificaciones[columna] = { ...codificacion, orden: ediciones.ordenes[columna] };
    }
    if (codificacion.tipo === "agrupacion" && ediciones.grupos[columna]) {
      codificaciones[columna] = { ...codificacion, grupos: ediciones.grupos[columna] };
    }
  }
  const conversiones = base.conversiones.map((c) => {
    const editada = ediciones.conversiones[c.columna];
    if (!editada) return c;
    return {
      ...c,
      condicion: editada.condicion,
      umbral: comoNumero(editada.umbral),
      restar: comoNumero(editada.restar),
      multiplicar: comoNumero(editada.multiplicar),
    } as Conversion;
  });
  // Un inmutable cuya columna se excluyó después ya no aplica (el núcleo rechazaría la columna inexistente).
  const conocimiento = ediciones.conocimiento && {
    ...ediciones.conocimiento,
    inmutables: (ediciones.conocimiento.inmutables ?? []).filter((c) => !base.columnas_excluidas.includes(c)),
  };
  const conConocimiento =
    conocimiento &&
    ((conocimiento.inmutables?.length ?? 0) > 0 ||
      (conocimiento.prohibidas?.length ?? 0) > 0 ||
      (conocimiento.obligatorias?.length ?? 0) > 0);
  // Sin conocimiento previo la clave no se envía: las decisiones quedan como antes de v0.7.
  const { conocimiento_previo: _, ...resto } = base;
  return { ...resto, codificaciones, conversiones, ...(conConocimiento ? { conocimiento_previo: conocimiento } : {}) };
}

interface ValorBorradores {
  obtener: (proyecto: string) => Borrador | undefined;
  fijar: (proyecto: string, cambiar: (anterior: Borrador) => Borrador) => void;
}

const ContextoBorradores = createContext<ValorBorradores | null>(null);

export function ProveedorBorradores({ children }: { children: ReactNode }) {
  const [borradores, setBorradores] = useState<Record<string, Borrador>>({});
  const obtener = useCallback((proyecto: string) => borradores[proyecto], [borradores]);
  const fijar = useCallback((proyecto: string, cambiar: (anterior: Borrador) => Borrador) => {
    setBorradores((todos) => ({ ...todos, [proyecto]: cambiar(todos[proyecto] ?? BORRADOR_VACIO) }));
  }, []);
  const valor = useMemo(() => ({ obtener, fijar }), [obtener, fijar]);
  return <ContextoBorradores.Provider value={valor}>{children}</ContextoBorradores.Provider>;
}

export function useBorrador(proyecto: string) {
  const contexto = useContext(ContextoBorradores);
  if (!contexto) throw new Error("useBorrador debe usarse dentro de ProveedorBorradores");
  const { obtener, fijar } = contexto;
  const borrador = obtener(proyecto);
  return useMemo(
    () => ({
      /** `undefined` hasta que se inicializa (desde decisiones guardadas o vacío). */
      borrador,
      inicializar: (inicial: Borrador) => fijar(proyecto, () => inicial),
      elegir: (hallazgo: string, accion: string) =>
        fijar(proyecto, (b) => ({
          ...b,
          elecciones: { ...b.elecciones, [hallazgo]: accion },
          confirmadas: { ...b.confirmadas, [hallazgo]: true },
        })),
      editar: (cambiar: (ediciones: Ediciones) => Ediciones) =>
        fijar(proyecto, (b) => ({ ...b, ediciones: cambiar(b.ediciones) })),
    }),
    [borrador, fijar, proyecto],
  );
}
