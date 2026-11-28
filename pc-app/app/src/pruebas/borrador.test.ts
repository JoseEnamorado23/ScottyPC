import { describe, expect, it } from "vitest";

import { aplicarEdiciones, BORRADOR_VACIO, borradorDesdeGuardadas, conInmutables } from "../estado/borrador";
import { decisionesPara } from "./utilidades";

describe("conocimiento previo en el borrador (v0.7)", () => {
  const base = decisionesPara({});

  it("sin inmutables no envía la clave (las decisiones quedan como antes)", () => {
    const decisiones = aplicarEdiciones(base, BORRADOR_VACIO.ediciones);
    expect("conocimiento_previo" in decisiones).toBe(false);
    const vacias = aplicarEdiciones(base, conInmutables(BORRADOR_VACIO.ediciones, []));
    expect("conocimiento_previo" in vacias).toBe(false);
  });

  it("marca inmutables y conserva las aristas guardadas al reabrir", () => {
    const guardadas = {
      ...base,
      conocimiento_previo: {
        inmutables: ["edad"],
        prohibidas: [{ origen: "temp", destino: "glucosa", justificacion: "" }],
        obligatorias: [],
      },
    };
    const borrador = borradorDesdeGuardadas(guardadas);
    const ediciones = conInmutables(borrador.ediciones, ["edad", "sexo"]);
    const decisiones = aplicarEdiciones(base, ediciones);
    expect(decisiones.conocimiento_previo).toEqual({
      inmutables: ["edad", "sexo"],
      prohibidas: [{ origen: "temp", destino: "glucosa", justificacion: "" }],
      obligatorias: [],
    });
  });

  it("no envía un inmutable cuya columna se excluyó", () => {
    const excluida = { ...base, columnas_excluidas: [...base.columnas_excluidas, "edad"] };
    const decisiones = aplicarEdiciones(excluida, conInmutables(BORRADOR_VACIO.ediciones, ["edad"]));
    expect("conocimiento_previo" in decisiones).toBe(false);
  });
});
