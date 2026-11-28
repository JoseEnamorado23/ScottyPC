// Tipo sugerido de cada columna (pcapp_nucleo.esquema): confianza, motivos y, si hay duda, la pregunta con sus
// opciones. La elección se guarda en el borrador como «esquema:<columna>»; el núcleo la aplica al previsualizar.
import { Badge, Button, Card, Group, Select, Stack, Switch, Table, Text, Tooltip } from "@mantine/core";
import { useState } from "react";

import type { Esquemas } from "../api/cliente";
import { eleccionEsquema } from "../estado/borrador";

type Esquema = Esquemas["EsquemaSugerido"];
type Columna = Esquemas["ColumnaSugerida"];

const TIPOS: Record<string, string> = {
  continua: "Numérica continua",
  discreta: "Numérica discreta",
  ordinal: "Ordinal",
  nominal: "Nominal",
  binaria: "Binaria",
  fecha: "Fecha",
  texto_libre: "Texto libre",
  identificador: "Identificador",
  dato_personal: "Dato personal",
  constante: "Constante",
  casi_constante: "Casi constante",
};

export const TRATAMIENTOS: Record<string, string> = {
  numerica: "Usar el número",
  ordinal: "Ordinal (por posición)",
  one_hot: "One-hot (una columna por categoría)",
  agrupar_raras: "Agrupar las categorías raras en «otras» (one-hot de las frecuentes)",
  binaria: "Binaria (0/1)",
  excluir: "Excluir del modelo",
  fecha: "Fecha (solo para separar por tiempo)",
};

const COLOR_CONFIANZA: Record<string, string> = { alta: "green", media: "yellow", baja: "orange" };

const SUBTIPOS: Record<string, string> = {
  correo: "correo",
  nombre: "nombre",
  telefono: "teléfono",
  documento: "documento",
  secuencial: "consecutivo",
  uuid: "UUID",
  codigo: "código",
};

interface Props {
  esquema: Esquema;
  elecciones: Record<string, string>;
  confirmadas: Record<string, boolean>;
  elegir: (identificador: string, accion: string) => void;
}

export function TiposColumna({ esquema, elecciones, confirmadas, elegir }: Props) {
  const [soloPendientes, setSoloPendientes] = useState(false);
  const columnas = esquema.columnas.filter((c) => c.nombre !== esquema.objetivo);
  const pendiente = (c: Columna) => !!c.pregunta && !confirmadas[eleccionEsquema(c.nombre)];
  const visibles = soloPendientes ? columnas.filter(pendiente) : columnas;
  const pendientes = columnas.filter(pendiente).length;
  const resueltas = columnas.filter((c) => !c.pregunta).length;

  return (
    <Card withBorder>
      <Stack gap="xs">
        <Group justify="space-between">
          <div>
            <Text fw={600}>Tipos de columna</Text>
            <Text size="sm" c="dimmed">
              {resueltas} de {columnas.length} columnas se resuelven solas (confianza alta).{" "}
              {pendientes > 0 ? `${pendientes} por confirmar.` : "Nada por confirmar."} Los identificadores y datos
              personales se excluyen salvo que elija otra cosa.
            </Text>
          </div>
          <Switch
            label="Solo por confirmar"
            checked={soloPendientes}
            onChange={(e) => setSoloPendientes(e.currentTarget.checked)}
          />
        </Group>
        <Table fz="sm" verticalSpacing={4}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Columna</Table.Th>
              <Table.Th>Tipo sugerido</Table.Th>
              <Table.Th>Motivo</Table.Th>
              <Table.Th>Tratamiento</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {visibles.map((c) => {
              const id = eleccionEsquema(c.nombre);
              const opciones = c.pregunta
                ? c.pregunta.opciones.map((o) => ({ value: o.valor, label: TRATAMIENTOS[o.valor] ?? o.etiqueta }))
                : Object.entries(TRATAMIENTOS).map(([value, label]) => ({ value, label }));
              const valor = elecciones[id] ?? c.pregunta?.sugerida ?? c.tratamiento;
              return (
                <Table.Tr key={c.nombre} data-testid={`tipo-${c.nombre}`}>
                  <Table.Td>
                    <Text size="sm" fw={500}>
                      {c.nombre}
                    </Text>
                    {pendiente(c) && (
                      <Badge size="xs" color="orange" variant="light">
                        Por confirmar
                      </Badge>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap">
                      <Text size="sm">
                        {TIPOS[c.tipo] ?? c.tipo}
                        {c.subtipo && SUBTIPOS[c.subtipo] ? ` (${SUBTIPOS[c.subtipo]})` : ""}
                      </Text>
                      <Badge size="xs" color={COLOR_CONFIANZA[c.confianza]} variant="light">
                        {c.confianza}
                      </Badge>
                    </Group>
                  </Table.Td>
                  <Table.Td maw={420}>
                    <Tooltip
                      multiline
                      w={420}
                      label={[...c.motivos, ...c.advertencias.map((a) => a.mensaje)].join(" ")}
                      openDelay={300}
                    >
                      <Text size="xs" c="dimmed" lineClamp={2}>
                        {c.pregunta ? c.pregunta.texto : c.motivos[0]}
                      </Text>
                    </Tooltip>
                    {c.advertencias.length > 0 && (
                      <Text size="xs" c="red">
                        {c.advertencias.map((a) => a.mensaje).join(" ")}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td miw={220}>
                    <Group gap={4} wrap="nowrap">
                      <Select
                        size="xs"
                        aria-label={`Tratamiento de ${c.nombre}`}
                        data={opciones}
                        value={valor}
                        allowDeselect={false}
                        onChange={(v) => v && elegir(id, v)}
                      />
                      {pendiente(c) && (
                        <Button size="compact-xs" variant="light" onClick={() => elegir(id, valor)}>
                          Confirmar
                        </Button>
                      )}
                    </Group>
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      </Stack>
    </Card>
  );
}
