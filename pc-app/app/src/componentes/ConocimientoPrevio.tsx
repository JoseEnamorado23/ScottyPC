// Conocimiento previo para PC (v0.7): marcar variables inmutables y ver las aristas prohibidas que se derivan.
// El núcleo (pcapp_nucleo.conocimiento) es quien deriva y aplica las prohibiciones en cada corrida del bootstrap;
// aquí solo se describen en lenguaje llano.
import { Card, List, MultiSelect, Stack, Text, Title } from "@mantine/core";

import type { Esquemas } from "../api/cliente";

type Conocimiento = Esquemas["ConocimientoPrevio"];

interface Props {
  /** Columnas que pueden marcarse (sin el objetivo ni las excluidas). */
  columnas: string[];
  objetivo: string | null | undefined;
  conocimiento: Conocimiento | null | undefined;
  cambiarInmutables: (inmutables: string[]) => void;
}

export function ConocimientoPrevio({ columnas, objetivo, conocimiento, cambiarInmutables }: Props) {
  const inmutables = (conocimiento?.inmutables ?? []).filter((c) => columnas.includes(c));
  const prohibidas = conocimiento?.prohibidas ?? [];
  const obligatorias = conocimiento?.obligatorias ?? [];
  return (
    <Stack gap="xs">
      <Title order={4}>Conocimiento previo</Title>
      <MultiSelect
        label="Variables inmutables"
        description="Variables que nunca cambian (edad, sexo, lugar de origen…). Solo otra inmutable puede causarlas: PC no les dejará recibir aristas de las demás en ninguna corrida del bootstrap."
        placeholder={inmutables.length ? undefined : "Ninguna marcada"}
        data={columnas}
        value={inmutables}
        onChange={cambiarInmutables}
        searchable
        clearable
        nothingFoundMessage="Sin columnas"
      />
      <Card withBorder>
        <Text size="sm" fw={500}>
          Aristas prohibidas que se derivan
        </Text>
        <List size="sm" mt={4}>
          {objetivo && (
            <List.Item>
              <b>{objetivo}</b> → cualquier variable: el objetivo es el resultado, no causa a las demás.
            </List.Item>
          )}
          <List.Item>
            Entre las columnas one-hot de una misma variable categórica: sus categorías son excluyentes; su
            dependencia no es causal.
          </List.Item>
          {inmutables.map((c) => (
            <List.Item key={c}>
              cualquier variable no inmutable → <b>{c}</b>: está marcada como inmutable.
            </List.Item>
          ))}
          {prohibidas.map((a) => (
            <List.Item key={`p:${a.origen}->${a.destino}`}>
              <b>{a.origen}</b> → <b>{a.destino}</b> (declarada){a.justificacion ? `: ${a.justificacion}` : ""}
            </List.Item>
          ))}
        </List>
        {obligatorias.length > 0 && (
          <>
            <Text size="sm" fw={500} mt="xs">
              Aristas obligatorias
            </Text>
            <List size="sm" mt={4}>
              {obligatorias.map((a) => (
                <List.Item key={`o:${a.origen}->${a.destino}`}>
                  <b>{a.origen}</b> → <b>{a.destino}</b>
                  {a.justificacion ? `: ${a.justificacion}` : ""}
                </List.Item>
              ))}
            </List>
          </>
        )}
        <Text size="xs" c="dimmed" mt="xs">
          En una variable categórica en one-hot, la prohibición se aplica a cada una de sus columnas. Quedan en el
          registro de decisiones del análisis.
        </Text>
      </Card>
    </Stack>
  );
}
