# INICIO — Guía de arranque y uso de RSVP

Guía práctica para levantar la plataforma y empezar a leer. Los comandos están verificados
contra este repositorio; si algo cambia, la fuente de verdad es el `Makefile` y `docs/architecture/PLAN_RSVP.md`.

## 1. Prerrequisitos

- **Docker** con **Docker Compose** (todo el stack corre en contenedores: API, web, Postgres, Redis, Garage, proxy).
- **GNU Make**.
- (Solo para desarrollo) Python 3 en el host para el venv de herramientas: `make tools` crea `.venv` e instala lo necesario.

## 2. Arrancar el stack

```bash
make bootstrap   # crea .env con secretos generados y verifica prerrequisitos (solo la primera vez)
make build       # construye las imágenes de los contenedores
make up          # levanta el stack en segundo plano
make migrate     # aplica las migraciones de base de datos (Alembic)
make health      # comprueba la salud de cada servicio y el punto de entrada de punta a punta
```

Al terminar, la aplicación está en **http://127.0.0.1:8080** (el puerto lo fija `APP_PORT` en `.env`).

Comandos útiles del día a día:

| Comando | Qué hace |
|---|---|
| `make logs` | Sigue los logs de la aplicación |
| `make ps` | Lista los servicios y su estado |
| `make down` | Para el stack **sin** borrar datos |
| `make clean-data` | ⚠️ DESTRUCTIVO: borra los volúmenes locales (pide confirmación) |
| `make ci` | Corre todas las verificaciones exactamente como CI |

> Si `make health` responde 502 justo después de `make up`, puede ser la carrera de arranque de
> api/worker: espera unos segundos y vuelve a intentarlo.

## 3. Crear tu cuenta

1. Abre **http://127.0.0.1:8080/login**.
2. En el formulario de **registro** indica: *slug del tenant* (el nombre de tu organización o
   espacio personal), *correo*, *nombre visible* y *contraseña*.
3. Si la cuenta u organización ya existe el registro responde 409 y se muestra el error: **no**
   se entra automáticamente. Inicia sesión en el formulario de entrada con tu correo y
   contraseña. Las contraseñas nuevas requieren al menos 10 caracteres.

La sesión se guarda en una cookie de primera parte (mismo origen, a través del proxy de Next.js);
no hay tokens en URLs.

## 4. Añadir contenido (documentos)

1. En la página principal (**Biblioteca**), usa la sección **«Subir un documento»**.
2. Selecciona el archivo. El título se toma del nombre del archivo (sin extensión).
3. Formatos aceptados: **TXT, Markdown, HTML, DOCX, EPUB y PDF**.
4. El documento aparece en la biblioteca con su estado de procesamiento:
   `En cola` → `Procesando` → `Listo` (o `Error`). El procesamiento es asíncrono (worker);
   actualiza la lista para ver el avance.

Cuando el documento está **Listo** puedes:

- **Leerlo en modo tradicional**: entra al documento desde la biblioteca. La posición se restaura
  con `?at=` y puedes copiar el enlace de posición.
- **Leerlo en RSVP (reproducción palabra a palabra)**: desde el documento, la ruta `rsvp`.
  La velocidad se controla dentro del reproductor; la posición persiste automáticamente.

## 5. Calibración, evaluación y entrenamiento (solo API por ahora)

Estas capacidades **existen en el backend pero aún no tienen interfaz web** (llegan en fases
posteriores del plan):

- **Calibración**: protocolo corto que ajusta tu perfil de velocidad de lectura.
- **Evaluación**: preguntas de comprensión sobre lo leído.
- **Entrenamiento**: planes por modo que respetan el perfil calibrado.

Los endpoints corresponden a los routers `calibration`, `assessment` y `training` de la API
(`apps/api/app/api/`), autenticados con la misma cookie de sesión. Las decisiones de diseño
están en `docs/decisions/` (ADR 0028–0030).

## 6. Lectura sin conexión (PWA)

- La aplicación es **instalable**: desde el navegador, usa «Instalar app» en la barra de direcciones.
- Cada documento `Listo` tiene un botón **«Descargar para offline»**; los descargados se marcan
  **«Disponible offline»** y se leen sin conexión (ambos modos de lectura).
- **Salir** (botón en el nav de Cuenta) borra las descargas locales y las cachés antes de cerrar
  la sesión. La copia local no está cifrada por la plataforma: si pierdes el dispositivo, borra
  la sesión desde él; por eso la descarga es siempre una acción explícita tuya.

## 7. Desarrollo y verificación

```bash
make test        # todas las suites de tests
make lint        # formato y lint de Python y TypeScript
make typecheck   # tipos de Python y TypeScript
make ci          # todos los gates locales, exactamente como CI
```

Documentación de arquitectura y decisiones: `docs/architecture/PLAN_RSVP.md` (plan por fases) y
`docs/decisions/` (ADRs numerados).
