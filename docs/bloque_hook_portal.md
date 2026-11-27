# Protección contra datos reales para el repositorio del portal

Bloque para copiar en el repositorio del portal: el mismo `.gitignore` y el mismo hook de pre-commit que
ScottyPC, adaptados. Desde aquí no se toca el portal; quien lo aplique ajusta las rutas marcadas.

## 1. `.gitignore`

```
# Datos reales: nunca en el repositorio
*.csv
*.parquet
*.scotty
*.xlsx
*.xls
# Fixtures sintéticos de pruebas (ajustar la ruta a la del portal)
!tests/fixtures/**
```

Si el portal sirve un `.scotty` de ejemplo, que sea **sintético** (p. ej. uno de
`pc-app/nucleo/tests/fixtures/formatos/` de ScottyPC) y que esté en la carpeta permitida.

## 2. `.githooks/`

- `.githooks/pre-commit`: el hook de abajo (el de ScottyPC con otra carpeta permitida).
- `.githooks/datos_permitidos.txt`: lista explícita de archivos de datos que sí se pueden versionar fuera de la
  carpeta permitida, uno por línea; cada uno con su entrada en `DATOS.md`. Si el portal no versiona
  ninguno, se deja solo con un comentario y basta un `DATOS.md` vacío (o se quita esa parte del hook).
- `.githooks/grandes_permitidos.txt`: archivos de más de 5 MB que sí se pueden versionar (solo un comentario
  al principio).
- `.gitattributes` con `.githooks/* text eol=lf`, para que el hook no se rompa con finales de línea de Windows.

```sh
#!/bin/sh
# Pre-commit del portal: impide versionar datos reales (p. ej. datos de estudiantes de la UCC).
#
# Rechaza el commit si, entre los archivos que se van a commitear (añadidos, modificados, copiados o
# renombrados), hay:
#   1. un .csv, .parquet, .scotty, .xlsx o .xls fuera de las carpetas de datos sintéticos y fixtures de
#      pruebas que no esté en .githooks/datos_permitidos.txt (aunque se haya añadido con `git add -f`);
#   2. un archivo de más de 5 MB que no esté en .githooks/grandes_permitidos.txt.
# Además exige que cada ruta de .githooks/datos_permitidos.txt tenga su entrada en DATOS.md (la versión
# que se va a commitear), escrita entre comillas invertidas: `ruta`.
# Los archivos que ya estaban versionados y no se tocan no se revisan.
#
# Activación (una vez por clon):  git config core.hooksPath .githooks
# Para saltarlo conscientemente:   git commit --no-verify   (solo si sabe que no son datos reales)

carpetas_permitidas='^(tests/fixtures/)'   # ajustar a la carpeta de fixtures sintéticos del portal
extensiones_datos='\.(csv|parquet|scotty|xlsx|xls)$'
limite_bytes=5242880
raiz=$(git rev-parse --show-toplevel)
lista_datos="$raiz/.githooks/datos_permitidos.txt"
lista_grandes="$raiz/.githooks/grandes_permitidos.txt"

# Líneas útiles de una lista (sin comentarios, líneas vacías ni \r de Windows).
leer_lista() {
    [ -f "$1" ] && tr -d '\r' < "$1" | grep -vE '^[[:space:]]*(#|$)'
}

en_lista() {  # en_lista <archivo_lista> <ruta>
    leer_lista "$1" | grep -qxF "$2"
}

archivos=$(git -c core.quotepath=off diff --cached --name-only --diff-filter=ACMR)
[ -z "$archivos" ] && exit 0

datos=""
grandes=""
while IFS= read -r ruta; do
    [ -z "$ruta" ] && continue
    if printf '%s\n' "$ruta" | grep -qiE "$extensiones_datos"; then
        if ! printf '%s\n' "$ruta" | grep -qE "$carpetas_permitidas" && ! en_lista "$lista_datos" "$ruta"; then
            datos="$datos
  - $ruta"
        fi
    fi
    tamano=$(git cat-file -s ":$ruta" 2>/dev/null || echo 0)
    if [ "$tamano" -gt "$limite_bytes" ] && ! en_lista "$lista_grandes" "$ruta"; then
        grandes="$grandes
  - $ruta ($((tamano / 1048576)) MB)"
    fi
done <<FIN
$archivos
FIN

# Cada archivo permitido debe estar documentado en el DATOS.md del índice.
datos_md=$(git show :DATOS.md 2>/dev/null | tr -d '\r')
sin_documentar=""
lista=$(leer_lista "$lista_datos")
while IFS= read -r ruta; do
    [ -z "$ruta" ] && continue
    if ! printf '%s\n' "$datos_md" | grep -qF "\`$ruta\`"; then
        sin_documentar="$sin_documentar
  - $ruta"
    fi
done <<FIN
$lista
FIN

if [ -n "$datos" ] || [ -n "$grandes" ] || [ -n "$sin_documentar" ]; then
    echo "pre-commit: commit rechazado." >&2
    if [ -n "$datos" ]; then
        echo "" >&2
        echo "Archivos de datos fuera de tests/fixtures/ que no están en .githooks/datos_permitidos.txt:$datos" >&2
        echo "Los datos reales no se versionan: se documentan en DATOS.md y se dejan en local." >&2
        echo "Los datos sintéticos nuevos van en tests/fixtures/." >&2
    fi
    if [ -n "$grandes" ]; then
        echo "" >&2
        echo "Archivos de más de 5 MB que no están en .githooks/grandes_permitidos.txt:$grandes" >&2
    fi
    if [ -n "$sin_documentar" ]; then
        echo "" >&2
        echo "Archivos de .githooks/datos_permitidos.txt sin su entrada en DATOS.md (se busca \`ruta\` en la versión del índice):$sin_documentar" >&2
        echo "Agregue su entrada (origen, autores, licencia) a DATOS.md y haga git add DATOS.md." >&2
    fi
    echo "" >&2
    echo "Quítelos del índice con: git restore --staged <archivo>" >&2
    echo "Si está seguro de que no son datos reales: git commit --no-verify" >&2
    exit 1
fi
exit 0
```

## 3. Activarlo y documentarlo

En el README del portal:

> **Protección contra datos reales.** Actívela una vez en cada clon: `git config core.hooksPath .githooks`.
> El hook rechaza `.csv`, `.parquet`, `.scotty`, `.xlsx` y `.xls` fuera de `tests/fixtures/` salvo los de
> `.githooks/datos_permitidos.txt` (cada uno documentado en `DATOS.md`), y cualquier archivo de más de 5 MB no
> listado en `.githooks/grandes_permitidos.txt`.

Para comprobar que no queda nada versionado: `git ls-files | grep -iE '\.(csv|parquet|scotty|xlsx|xls)$'`. Si
aparece un archivo con datos reales, se quita del árbol con `git rm --cached <archivo>` (el historial no se
reescribe).
