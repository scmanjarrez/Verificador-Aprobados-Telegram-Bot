# Verificador de aprobados (bot de Telegram)

Admite en el grupo privado de aprobados solo a quien figure en los listados
oficiales (PDF del INAP/BOE). Conflictos (acceso ya usado) pasan a revisión
manual de un admin.

## Qué hace
- Quien pulsa el enlace de solicitud escribe al bot por privado, envía
  nombre y apellidos más las 4 cifras visibles del DNI/NIE.
- Si figura en el listado y no tiene acceso previo → se aprueba la entrada.
- Si ya fue usado por otra cuenta → no se aprueba; tarjeta al chat de admins
  con botones `Aprobar nueva (reasignar)` / `Rechazar`.
- Intentos limitados por usuario (`max-attempts`, por defecto 3).
- Campaña para miembros actuales: `/verificar` (en privado).
- `/estado` (solo en el chat de admins): recuento de miembros sin verificar.

## Privacidad
- El listado es público (BOE). Se carga en memoria al arrancar.
- Se guarda solo un seudónimo: `HMAC-SHA256(pepper, nombre|4cifras)`.
  Sin `pepper` no se puede revertir a nombres.
- Lo que escribe el usuario no se persiste ni se registra en logs.
- Base SQLite (`data-dir`, por defecto `data/verificador.db`): tabla `claims`
  (seudónimo + `user_id`) y tabla
  `conflicts` (solo mientras hay un conflicto abierto).
- Detalles de un conflicto solo viajan en el mensaje al chat de admins.

## Flujo del listado (TXT)
El bot **nunca lee PDF**. Los PDF se convierten una vez a TXT:

```sh
uv run verificador-bot extract [carpeta_pdf] [salida_txt]
```

- Sin argumentos: lee los PDF de `docs/` y escribe `docs/aprobados.txt`
  (nombres y 4 cifras, sin duplicados).
- El bot lee la ruta `path` de `[roster-settings]` (por defecto
  `docs/aprobados.txt`).
- Repetir la conversión solo si cambian los PDF.

## Instalación
Requisitos: Python 3.12 y [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp config/config.toml.template config/config.toml
```

Después editar `config/config.toml` con los valores reales. No subir
`config/config.toml` al repositorio (contiene el token y el pepper).

## Configuración (`config/config.toml`)
Todos los parámetros están en `config/config.toml`, copiado desde
`config/config.toml.template`. No se usan variables de entorno.
El fichero es obligatorio; si falta o un valor no es válido, el bot no arranca.

**`[bot-settings]`**
| Clave | Descripción |
|---|---|
| `log-level` | Nivel de log: `DEBUG`, `INFO`, `WARNING`, `ERROR` o `CRITICAL`. |
| `max-attempts` | Intentos fallidos permitidos antes de bloquear (por defecto `3`). |
| `attempts-ttl-seconds` | Segundos hasta que caducan los intentos fallidos (por defecto `3600`). |
| `use-webhooks` | `false` = polling (por defecto); `true` = webhook. Ver "Modos de recepción". |
| `webhook-url` | URL pública HTTPS a la que Telegram envía las actualizaciones (solo con webhook). |
| `webhook-listen` | Dirección local donde escucha el bot (por defecto `127.0.0.1`). |
| `webhook-port` | Puerto local donde escucha el bot (por defecto `8080`). |
| `webhook-url-path` | Ruta añadida a `webhook-url` y comprobada por el servidor. Puede ser vacía. |
| `webhook-secret-token` | (opcional) Secreto que Telegram envía en la cabecera `X-Telegram-Bot-Api-Secret-Token`. |

**`[telegram-settings]`**
| Clave | Descripción |
|---|---|
| `token` | Token del bot (@BotFather). |
| `admin-ids` | Lista de IDs de usuario con privilegios de admin. |
| `admin-chat-id` | ID del chat de admins (conflictos y `/estado`). |
| `group-id` | ID del grupo privado de aprobados. |
| `group-invite-url` | Enlace de invitación al grupo, mostrado a quien se verifica. |

**`[roster-settings]`**
| Clave | Descripción |
|---|---|
| `convocatoria` | Nombre de la convocatoria, mostrado en los mensajes a usuarios. |
| `path` | TXT del listado, una línea por persona (nombre y 4 cifras). |
| `pepper` | Secreto del HMAC, mínimo 16 caracteres. |

**`[paths-settings]`** (opcional)
| Clave | Descripción |
|---|---|
| `data-dir` | Carpeta de datos de ejecución (base SQLite). Por defecto `data`. |
| `database` | Override de la ruta de la base SQLite. Por defecto `<data-dir>/verificador.db`. |

Ejemplo mínimo:

```toml
[telegram-settings]
token = "123456:ABC..."
admin-ids = [123456789]
admin-chat-id = -1009876543210
group-id = -1001234567890
group-invite-url = "https://t.me/+CODIGO"

[roster-settings]
convocatoria = "Convocatoria 2026"
pepper = "cadena-secreta-larga-aleatoria"
```

## Setup en Telegram
1. Crear el bot con @BotFather. Desactivar "Allow Groups" tras añadirlo.
2. En el grupo, hacer admin al bot con permisos de invitar y restringir miembros.
3. Crear un enlace de invitación con "Solicitar aprobación de admin".
   Revocar los enlaces antiguos y quitar a los miembros normales el permiso
   de añadir miembros.
4. Crear un chat de admins aparte y usar su ID como `admin-chat-id`.

## Modos de recepción
- **Polling** (`use-webhooks = false`, por defecto): el bot pregunta a
  Telegram por nuevas actualizaciones. No necesita puertos ni URL pública.
- **Webhook** (`use-webhooks = true`): Telegram envía las actualizaciones a
  `webhook-url` + `webhook-url-path`. El bot escucha en
  `webhook-listen:webhook-port` (HTTP local). Hay que poner un reverse proxy
  (nginx, Caddy, etc.) delante que sirva HTTPS públicamente y reenvíe a ese
  host y puerto. No exponer el puerto del bot directamente.

## Comandos
Los comandos se publican en Telegram al arrancar el bot y se eliminan al
pararlo.

| Comando | Dónde | Función |
|---|---|---|
| `/start` | privado | Inicia la verificación. |
| `/verificar` | privado | Campaña: verifica a miembros que ya estaban en el grupo. |
| `/estado` | chat de admins | Muestra cuántos miembros faltan por verificar. |
| `/ayuda` | privado y chat de admins | Lista los comandos disponibles. |

`/ayuda` se genera automáticamente desde el registro de comandos
(`src/verificador_bot/commands.py`). Para añadir un comando, registrarlo
en ese módulo con su handler; aparecerá en la ayuda y en el menú de Telegram.

Ejecución:

```sh
uv run verificador-bot run
```

Validar el listado TXT antes de arrancar (opcional):

```sh
uv run verificador-bot check-roster [--path docs/aprobados.txt] [--verbose]
```

## Docker
Imagen multietapa definida en `docker/Dockerfile` (target `final`), con
`docker/docker-compose.yaml`.

```sh
docker compose -f docker/docker-compose.yaml build
docker compose -f docker/docker-compose.yaml up -d
docker compose -f docker/docker-compose.yaml logs -f
docker compose -f docker/docker-compose.yaml down
```

Volúmenes montados desde el host:
- `../config` → `/app/config` (solo lectura): `config.toml`.
- `../docs` → `/app/docs` (solo lectura): listado TXT (`aprobados.txt`).
- `../data` → `/app/data`: base SQLite. Es la única ruta escribible
  (el contenedor tiene el FS de solo lectura).

Requisitos en el host:
- `data/` debe existir y ser escribible por uid 1000 (el contenedor corre
  como `1000:1000`): `mkdir -p data && sudo chown 1000:1000 data`.
- En `config.toml`, `[paths-settings]` `data-dir` debe quedarse en `data`
  (la ruta que está montada como volumen).
- Para webhook, descomentar `ports` en el compose, poner
  `webhook-listen = "0.0.0.0"` en `config.toml` y dejar el reverse proxy
  delante. Con polling no hacen falta puertos.

## Límites
- Los datos del listado son públicos: nombre y 4 cifras pueden aparecer en
  el PDF. Alguien con el PDF podría suplantar a otra persona. Mitigación:
  una sola cuenta por entrada y revisión manual de conflictos por un admin.
- La API de Telegram no permite listar miembros. El bot sabe cuántos faltan
  (`/estado`), no quiénes. La revisión y expulsión de quien no se verifique
  la hacen los admins.
