import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Esquemas } from "../api/cliente";
import { completarCon, conSupuesto, confirmados, intervencionesDe, supuestosDe } from "../estado/prescripcion";
import { RESULTADO, configuracion, simulacionPrescripcion, sinPrescriptivas, supuestosSinConfirmar } from "./datosPrescripcion";
import { renderizar, type Peticion } from "./utilidades";

const peticionesA = (peticiones: Peticion[], metodo: string, ruta: string) =>
  peticiones.filter((p) => p.metodo === metodo && p.ruta === ruta);

describe("Prescripción (lógica de presentación)", () => {
  it("la declaración de supuestos guarda la fecha solo con las tres casillas marcadas", () => {
    let c = configuracion(false);
    c = conSupuesto(c, "BMI", "modificable_por_decision", true, () => "F1");
    c = conSupuesto(c, "BMI", "medida_antes_del_resultado", true, () => "F2");
    expect(supuestosDe(c, "BMI").confirmado_en).toBeNull();
    c = conSupuesto(c, "BMI", "no_define_el_objetivo", true, () => "F3");
    expect(supuestosDe(c, "BMI").confirmado_en).toBe("F3");
    expect(confirmados(supuestosDe(c, "BMI"))).toBe(true);
    c = conSupuesto(c, "BMI", "medida_antes_del_resultado", false);
    expect(confirmados(supuestosDe(c, "BMI"))).toBe(false);
    expect(supuestosDe(c, "BMI").confirmado_en).toBeNull();
  });

  it("completa las acciones de nuevas prescriptivas sin pisar las editadas", () => {
    const borrador = configuracion(false);
    borrador.acciones.BMI = { ...borrador.acciones.BMI, costo: 3 };
    const completada = configuracion(false);
    completada.acciones = {
      ...completada.acciones,
      Age: { variable: "Age", permitida: true, direccion: "ambas", minimo: 21, maximo: 81, cambio_maximo: 15, costo: 1, estados_permitidos: null },
    };
    const nuevo = completarCon(borrador, completada);
    expect(nuevo.acciones.BMI.costo).toBe(3);
    expect(Object.keys(nuevo.acciones)).toEqual(["BMI", "Glucose", "Age"]);
    expect(nuevo.supuestos?.Age?.confirmado_en).toBeNull();
  });

  it("una prescripción se convierte en intervenciones «fijar» del explorador", () => {
    expect(intervencionesDe(RESULTADO)).toEqual({ Glucose: { modo: "fijar", valor: 131 }, BMI: { modo: "fijar", valor: 30.1 } });
  });
});

describe("Prescripción: pantalla", () => {
  it("muestra siempre el aviso y los bloqueantes con su acción", async () => {
    const usuario = userEvent.setup();
    renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion({ problemas: [sinPrescriptivas] }));
    expect(await screen.findByTestId("aviso-prescripcion")).toHaveTextContent(
      "Recomendaciones basadas en datos observacionales. No reemplazan el criterio de un experto ni una validación experimental.",
    );
    const lista = await screen.findByTestId("aplicabilidad");
    expect(within(lista).getByText(/Con estos datos no hay variables prescriptivas/)).toBeInTheDocument();
    await usuario.click(await screen.findByRole("tab", { name: "Caso individual" }));
    await usuario.click(within(lista).getByRole("button", { name: "Ir a la configuración" }));
    expect(await screen.findByTestId("tabla-acciones")).toBeInTheDocument();
  });

  it("«Ir a la configuración» lleva a la sección donde se resuelve cada problema", async () => {
    const usuario = userEvent.setup();
    const desplazados: string[] = [];
    const espia = vi.spyOn(window.HTMLElement.prototype, "scrollIntoView").mockImplementation(function (this: HTMLElement) {
      desplazados.push(this.id);
    });
    try {
      renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion({ problemas: [supuestosSinConfirmar, sinPrescriptivas] }));
      const lista = await screen.findByTestId("aplicabilidad");
      await screen.findByTestId("tabla-acciones");
      const botones = within(lista).getAllByRole("button", { name: "Ir a la configuración" });
      await usuario.click(botones[0]);
      await waitFor(() => expect(desplazados.at(-1)).toBe("seccion-supuestos"));
      await usuario.click(botones[1]);
      await waitFor(() => expect(desplazados.at(-1)).toBe("seccion-modificables"));
    } finally {
      espia.mockRestore();
    }
  });

  it("la declaración de supuestos se confirma por variable y se guarda con fecha", async () => {
    const usuario = userEvent.setup();
    const sidecar = renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion({ guardada: false, confirmada: false }));
    const bmi = await screen.findByTestId("supuestos-BMI");
    for (const casilla of within(bmi).getAllByRole("checkbox")) await usuario.click(casilla);
    expect(within(bmi).getByText(/Confirmado el/)).toBeInTheDocument();
    expect(screen.getByText(/Falta confirmar: Glucose/)).toBeInTheDocument();
    await usuario.click(screen.getByRole("button", { name: "Guardar configuración" }));
    await waitFor(() => expect(peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")).toHaveLength(1));
    const cuerpo = peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")[0]
      .cuerpo as Esquemas["ConfiguracionPrescripcion"];
    expect(cuerpo.supuestos?.BMI?.confirmado_en).toBeTruthy();
    expect(cuerpo.supuestos?.Glucose?.confirmado_en).toBeNull();
  });

  it("el paso de cada variable se edita y se guarda en la configuración", async () => {
    const usuario = userEvent.setup();
    const sidecar = renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion({ guardada: false, confirmada: false }));
    const paso = await screen.findByLabelText("Paso de Glucose");
    await usuario.clear(paso);
    await usuario.type(paso, "0,5");
    await usuario.click(screen.getByRole("button", { name: "Guardar configuración" }));
    await waitFor(() => expect(peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")).toHaveLength(1));
    const cuerpo = peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")[0]
      .cuerpo as Esquemas["ConfiguracionPrescripcion"];
    expect(cuerpo.acciones.Glucose.paso).toBe(0.5);
  });

  it("mínimo, máximo y cambio máximo aceptan decimales con coma sin perder lo escrito", async () => {
    const usuario = userEvent.setup();
    const sidecar = renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion({ guardada: false, confirmada: false }));
    const minimo = (await screen.findByLabelText("Mínimo de Glucose")) as HTMLInputElement;
    const cambio = screen.getByLabelText("Cambio máximo de Glucose") as HTMLInputElement;
    await usuario.clear(minimo);
    await usuario.type(minimo, "60,");
    expect(minimo.value).toBe("60,");                 // el decimal a medio escribir no se pierde
    await usuario.type(minimo, "5");
    expect(minimo.value).toBe("60,5");
    await usuario.clear(cambio);
    await usuario.type(cambio, "12.5");
    await usuario.click(screen.getByRole("button", { name: "Guardar configuración" }));
    await waitFor(() => expect(peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")).toHaveLength(1));
    const accion = (peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")[0]
      .cuerpo as Esquemas["ConfiguracionPrescripcion"]).acciones.Glucose;
    expect(accion.minimo).toBe(60.5);
    expect(accion.cambio_maximo).toBe(12.5);
    expect(accion.maximo).toBe(198);                   // lo no tocado no cambia
  });

  it("con la meta por defecto dice que no suma el margen de seguridad", async () => {
    const base = simulacionPrescripcion();
    const anterior = base["GET /proyectos/p1/prescripcion/configuracion"];
    renderizar("/proyectos/p1/prescripcion", {
      ...base,
      "GET /proyectos/p1/prescripcion/configuracion": {
        ...anterior,
        configuracion: { ...anterior.configuracion, reglas: "v0.7", margen_seguridad: 0.1 },
        objetivo_por_defecto: { direccion: "bajar", valor: 0.25, clase_positiva: 1 },
      },
    });
    expect(await screen.findByTestId("margen-seguridad")).toHaveTextContent("la meta por defecto ya deja un margen");
  });

  it("avisa de los valores por defecto anteriores y «Actualizar» pasa a las reglas v0.7", async () => {
    const usuario = userEvent.setup();
    const base = simulacionPrescripcion();
    const anterior = base["GET /proyectos/p1/prescripcion/configuracion"];
    const sidecar = renderizar("/proyectos/p1/prescripcion", {
      ...base,
      "GET /proyectos/p1/prescripcion/configuracion": {
        ...anterior, reglas_anteriores: true,
        configuracion_actualizada: { ...anterior.configuracion, reglas: "v0.7", margen_seguridad: 0.1 },
      },
    });
    const aviso = await screen.findByTestId("reglas-anteriores");
    expect(aviso).toHaveTextContent("Esta configuración usa los valores por defecto anteriores");
    await usuario.click(within(aviso).getByRole("button", { name: "Actualizar" }));
    expect(screen.queryByTestId("reglas-anteriores")).toBeNull();
    expect(screen.getByTestId("margen-seguridad")).toBeInTheDocument();
    await usuario.click(screen.getByRole("button", { name: "Guardar configuración" }));
    await waitFor(() => expect(peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")).toHaveLength(1));
    const guardada = peticionesA(sidecar.peticiones, "PUT", "/proyectos/p1/prescripcion/configuracion")[0]
      .cuerpo as Esquemas["ConfiguracionPrescripcion"];
    expect(guardada.reglas).toBe("v0.7");
    expect(guardada.margen_seguridad).toBe(0.1);
  });

  it("avisa de los límites de ordinales pasados a valores originales y de los que quedan distintos", async () => {
    renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion({
      avisosMigracion: [
        { variable: "BMI", mensaje: "Pasado a valores originales: límites [1, 3] (niveles) → [2, 4].", distinta: false },
        { variable: "Glucose", mensaje: "Revise: los niveles no están igualmente espaciados.", distinta: true },
      ],
    }));
    const aviso = await screen.findByTestId("avisos-migracion");
    expect(within(aviso).getByText(/Pasado a valores originales: límites \[1, 3\]/)).toBeInTheDocument();
    expect(within(aviso).getByText(/Revise: los niveles no están igualmente espaciados/)).toBeInTheDocument();
  });

  it("caso individual: acciones ordenadas, marcas, explicación y «Probar una variante»", async () => {
    const usuario = userEvent.setup();
    const sidecar = renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion());
    await usuario.click(await screen.findByRole("tab", { name: "Caso individual" }));
    const tarjeta = await screen.findByTestId("prescripcion-caso");
    expect(within(tarjeta).getByTestId("prescripcion-despues")).toHaveTextContent("25,0 %");
    expect(within(tarjeta).getByTestId("explicacion")).toHaveTextContent("Reducir Glucose de 148 a 131");
    expect(within(tarjeta).getByText("Requiere revisión")).toBeInTheDocument();
    const evidencia = within(tarjeta).getByTestId("evidencia-caso");
    expect(within(evidencia).getByText("Con respaldo en los datos")).toBeInTheDocument();
    expect(within(evidencia).getByText("35,0 %")).toBeInTheDocument();
    expect(within(evidencia).getByText("+25 pp")).toBeInTheDocument();
    const filas = within(within(tarjeta).getByTestId("acciones-prescritas")).getAllByRole("row").slice(1);
    expect(filas.map((f) => within(f).getAllByRole("cell")[0].textContent)).toEqual(["Glucose", "BMI"]);
    expect(peticionesA(sidecar.peticiones, "POST", "/proyectos/p1/prescripcion/caso")[0].cuerpo).toEqual({ caso: { indice_test: 7 } });

    await usuario.click(within(tarjeta).getByRole("button", { name: "Probar una variante" }));
    await waitFor(() =>
      expect(peticionesA(sidecar.peticiones, "POST", "/proyectos/p1/modelo-causal/contrafactual").at(-1)?.cuerpo).toEqual({
        caso: { indice_test: 7 },
        intervenciones: [{ variable: "BMI", tipo: "fijar", valor: 30.1 }, { variable: "Glucose", tipo: "fijar", valor: 131 }],
      }),
    );
  });

  it("lote: tabla filtrable por estado", async () => {
    const usuario = userEvent.setup();
    const sidecar = renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion());
    await usuario.click(await screen.findByRole("tab", { name: "Lote" }));
    const tabla = await screen.findByTestId("tabla-lote");
    await waitFor(() => expect(within(tabla).getAllByRole("row")).toHaveLength(3));
    await usuario.click(screen.getByText("No alcanzable (1)"));
    await waitFor(() => expect(within(screen.getByTestId("tabla-lote")).getAllByRole("row")).toHaveLength(2));
    expect(peticionesA(sidecar.peticiones, "GET", "/proyectos/p1/prescripcion/lotes/1").at(-1)?.consulta.filtro).toBe("no_alcanzable");
  });

  it("«Exportar para producción (.scotty)» pide la carpeta e inicia el trabajo de exportación", async () => {
    const usuario = userEvent.setup();
    vi.spyOn(window, "prompt").mockReturnValue("C:/destino");
    const trabajo = {
      id: "t9", proyecto_id: "p1", tipo: "exportacion_artefacto", estado: "en_curso", completadas: 0, total: 25, fallidas: 0,
      segundos_transcurridos: 0, segundos_restantes_estimados: null, mensaje: null, error: null, parametros: {},
      detalles: null, inicio: "2026-11-19T10:00:00+00:00", fin: null,
    };
    const sidecar = renderizar("/proyectos/p1/prescripcion", {
      ...simulacionPrescripcion(),
      "POST /proyectos/p1/prescripcion/exportar-artefacto": trabajo,
      "GET /trabajos/t9": trabajo,
    });
    await usuario.click(await screen.findByRole("tab", { name: "Lote" }));
    await usuario.click(await screen.findByRole("button", { name: "Exportar para producción (.scotty)" }));
    await waitFor(() => expect(peticionesA(sidecar.peticiones, "POST", "/proyectos/p1/prescripcion/exportar-artefacto")).toHaveLength(1));
    expect(peticionesA(sidecar.peticiones, "POST", "/proyectos/p1/prescripcion/exportar-artefacto")[0].cuerpo).toEqual({
      carpeta_destino: "C:/destino",
    });
  });

  it("evaluación: métricas, comparación de optimizadores y aviso de evaluación interna", async () => {
    const usuario = userEvent.setup();
    renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion());
    await usuario.click(await screen.findByRole("tab", { name: "Evaluación" }));
    const panel = await screen.findByTestId("evaluacion-prescriptor");
    expect(within(panel).getByText(/evaluación INTERNA/)).toBeInTheDocument();
    const comparacion = within(panel).getByTestId("comparacion-optimizadores");
    expect(within(comparacion).getByText("Genético")).toBeInTheDocument();
    expect(within(comparacion).getByText(/McNemar exacta/)).toHaveTextContent("p = 1");
    expect(within(panel).getByRole("img", { name: "Éxito según el cambio máximo (% del rango)" })).toBeInTheDocument();
  });

  it("evaluación: evidencia de vecinos y comparador de métodos; las antiguas avisan que no los tienen", async () => {
    const usuario = userEvent.setup();
    renderizar("/proyectos/p1/prescripcion", simulacionPrescripcion());
    await usuario.click(await screen.findByRole("tab", { name: "Evaluación" }));
    const vecinos = await screen.findByTestId("evidencia-vecinos");
    expect(within(vecinos).getByText("83,2 %")).toBeInTheDocument();
    expect(within(vecinos).getByText("+21 pp")).toBeInTheDocument();
    expect(within(vecinos).getByText("IC 95 %: +17 pp a +25 pp")).toBeInTheDocument();
    expect(within(vecinos).getByText("< 0,0001")).toBeInTheDocument();
    const comparador = screen.getByTestId("comparador-metodos");
    const filas = within(comparador).getAllByRole("row").slice(1);
    expect(filas.map((f) => within(f).getAllByRole("cell")[0].textContent)).toEqual([
      "Prescriptor causal", "Sin causalidad (modelo de referencia)", "Sin intervención",
    ]);
    // El gráfico no dibuja «sin intervención» (es el 0 de la escala).
    expect(within(comparador).getByRole("img", { name: "Mejora observada en los vecinos por método" })).toBeInTheDocument();
    expect(within(comparador).getByTestId("barra-sin_causalidad")).toHaveTextContent("−4 pp");
    expect(within(comparador).queryByTestId("barra-sin_intervencion")).toBeNull();

    await usuario.click(screen.getByRole("combobox", { name: "Evaluación" }));
    await usuario.click(await screen.findByRole("option", { name: /Evaluación 1/, hidden: true }));
    expect(await screen.findByTestId("sin-evidencia")).toBeInTheDocument();
  });
});
