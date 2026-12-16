# Verificador de aprobados

Admite en el grupo privado de aprobados solo a quien figure en el listado
oficial (PDF del INAP/BOE, convertido a TXT). Los conflictos (entrada ya usada
por otra cuenta) los resuelven los admins.

## Funcionamiento
1. **Solicitud de unión**: el bot escribe al usuario por privado. Este envía,
   en un solo mensaje, nombre y apellidos más las 4 cifras visibles del
   DNI/NIE. Máximo `max-attempts` intentos.
2. **Figura en el listado y la entrada no está usada**: se aprueba la solicitud.
3. **Entrada ya usada por otra cuenta**: no se aprueba. Se envía una tarjeta al
   chat de admins con tres botones:
   - `Aprobar nueva (reasignar)`: la entrada pasa a la cuenta nueva.
   - `Aprobar y expulsar anterior`: aprueba y expulsa a la cuenta anterior.
   - `Rechazar`.
4. **Miembros que ya estaban**: se verifican con `/verificar` en privado.
5. **Admins**: `/admin` abre el panel de admin (ver "Panel de admin").
6. **Limpieza**: con `clean-service-messages = true`, el bot borra en el grupo
   los mensajes de entrada y salida de miembros.

## Privacidad
- El listado es público (BOE) y se carga en memoria al arrancar. SQLite solo
  guarda un seudónimo `HMAC-SHA256(pepper, nombre|4cifras)` con el `user_id`
  (tabla `claims`) y los conflictos abiertos (tabla `conflicts`). Sin `pepper`,
  no es reversible.
- La tabla temporal `warnings` guarda el `user_id` y la hora del aviso de cada
  usuario avisado, hasta que se verifica, es expulsado o un admin cancela los
  avisos.
- Lo que escribe el usuario no se guarda ni se registra en logs.

## Instalación y ejecución
Requisitos: Python 3.12 y [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp config/config.toml.template config/config.toml   # editar con los valores reales
uv run python -m verificador_bot.extract [carpeta_pdf] [salida_txt]   # una vez; por defecto docs/ -> docs/aprobados.txt
uv run verificador-bot
```

- La configuración se lee al arrancar: reiniciar el bot tras editarla.

## Configuración
Todo se define en `config/config.toml` (copiado de la plantilla). Si falta el fichero o un valor no es válido, el bot no
arranca. `config/config.toml` contiene secretos y no se versiona.

**`[bot-settings]`**

| Clave | Por defecto | Descripción |
|---|---|---|
| `log-level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` o `CRITICAL`. |
| `max-attempts` | `3` | Intentos fallidos permitidos antes de bloquear. |
| `attempts-ttl-seconds` | `3600` | Segundos hasta que caducan los intentos fallidos. |
| `use-webhooks` | `false` | `false` = polling; `true` = webhook. |
| `webhook-url` | - | URL pública HTTPS. Obligatoria si `use-webhooks = true`. |
| `webhook-listen` | `127.0.0.1` | Dirección local donde escucha el bot. |
| `webhook-port` | `8080` | Puerto local donde escucha el bot. |
| `webhook-url-path` | `""` | Ruta añadida a `webhook-url`. Puede ser vacía. |
| `webhook-secret-token` | - | Opcional. Cabecera `X-Telegram-Bot-Api-Secret-Token`. |
| `clean-service-messages` | `true` | Borra mensajes de entrada/salida en el grupo (requiere "Eliminar mensajes"). |
| `verification-grace-seconds` | `86400` | Segundos que tiene cada usuario avisado para verificarse antes de la expulsión automática (86400 = 24 h). |
| `verification-check-interval-seconds` | `600` | Cada cuántos segundos se ejecuta la comprobación de expulsión automática (10 minutos). Bajarlo solo para pruebas. |

Para probar en local: p. ej. `verification-grace-seconds = 120` y `verification-check-interval-seconds = 10`.

- **Polling** (por defecto): el bot consulta a Telegram. No necesita puertos
  ni URL pública.
- **Webhook**: Telegram envía las actualizaciones a `webhook-url` +
  `webhook-url-path`. Poner delante un reverse proxy (nginx, Caddy...) que sirva
  HTTPS y reenvíe al `webhook-listen:webhook-port` del bot. No exponer el puerto
  directamente.

**`[telegram-settings]`** (todas obligatorias)

| Clave | Descripción |
|---|---|
| `token` | Token del bot (@BotFather). |
| `admin-ids` | Lista de IDs de usuario admin. |
| `admin-chat-id` | ID del chat de admins (conflictos y panel). |
| `group-id` | ID del grupo privado de aprobados. |
| `group-invite-url` | Enlace de invitación, mostrado a quien se verifica. |

**`[roster-settings]`**

| Clave | Por defecto | Descripción |
|---|---|---|
| `convocatoria` | - | Nombre de la convocatoria, usado en los mensajes. |
| `path` | `docs/aprobados.txt` | TXT del listado, una persona por línea. |
| `pepper` | - | Secreto del HMAC. Mínimo 16 caracteres. |

**`[paths-settings]`** (opcional)

| Clave | Por defecto | Descripción |
|---|---|---|
| `data-dir` | `data` | Carpeta de datos de ejecución. |
| `database` | `<data-dir>/verificador.db` | Override de la ruta SQLite. |

**`[telethon-settings]`** (opcional, solo para Auditar miembros)

| Clave | Por defecto | Descripción |
|---|---|---|
| `api-id` | - | ID de aplicación de my.telegram.org. Va junto con `api-hash`. |
| `api-hash` | - | Hash de aplicación de my.telegram.org. |
| `session-path` | `<data-dir>/telethon.session` | Fichero de sesión. |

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

## Configuración en Telegram
1. Crear el bot con @BotFather y poner su token en `token`.
2. Añadir el bot al grupo de aprobados como admin con los permisos
   "Invitar usuarios", "Bloquear usuarios" y "Eliminar mensajes".
3. En el grupo, crear un enlace de invitación con "Solicitar aprobación de
   admin". Revocar los enlaces antiguos y quitar a los miembros normales el
   permiso de añadir miembros.
4. Crear un chat de admins aparte, añadir el bot y usar su ID en
   `admin-chat-id`. Poner los IDs de los admins en `admin-ids`.

## Comandos

| Comando | Dónde | Función |
|---|---|---|
| `/start` | privado | Inicia la verificación. |
| `/verificar` | privado | Verifica a miembros que ya estaban en el grupo. |
| `/ayuda` | cualquier chat | Lista los comandos disponibles. |
| `/estado` | chat de admins | Recuento de miembros sin verificar. |
| `/admin` | chat de admins | Panel con botones. |

El menú de comandos se publica en Telegram al arrancar y se elimina al parar.
`/ayuda` se genera desde la misma lista de comandos.

## Panel de admin (`/admin`)
Solo responde en el chat de admins y a los IDs de `admin-ids`.

- **Estado**: recuento de miembros sin verificar.
- **Auditar miembros**: lista los miembros del grupo sin verificar (admins y
  bots excluidos). Solo lectura: no expulsa a nadie ni guarda nada. Si el
  listado es largo, llega como `no_verificados.txt`.
- **Avisar no verificados**: intenta un mensaje privado a cada miembro sin
  verificar. A quien no se pueda avisar en privado lo menciona en el grupo. El
  admin recibe un resumen. Cada usuario avisado inicia una cuenta atrás de
  `verification-grace-seconds` segundos; el reloj no se reinicia si se vuelve a
  avisar. Solo afecta a quien aún no tiene aviso.
- **Expulsión automática**: cada `verification-check-interval-seconds` segundos, por defecto 10 minutos, expulsa (ban + unban) a los avisados
  que siguen sin verificarse y cuyo plazo ha vencido. Omite admins
  (`admin-ids`) y a quien ya salió del grupo.
- **Cancelar expulsión automática**: borra todos los avisos pendientes.
- **Expulsar no verificados**: pide confirmación y caduca a los 10 minutos. Al
  confirmar vuelve a auditar y expulsa con ban + unban, para que puedan volver
  a pedir unirse.
- **Limpiar mensajes de servicio**: usa la cuenta de Telethon para recorrer el
  historial del grupo, reúne los avisos de entrada y salida y los borra con el
  bot (necesita el permiso "Eliminar mensajes"). Telegram puede negarse a borrar
  mensajes muy antiguos. Complementa a `clean-service-messages`, que solo limpia
  los mensajes nuevos mientras el bot está en marcha.
- Ni **Avisar** ni **Expulsar** afectan nunca a admins (`admin-ids`), bots ni a
  la cuenta de Telethon.
- Un bot no puede escribir en privado a quien nunca ha abierto el chat con él;
  por eso se usan las menciones en el grupo.

### Auditar miembros: requisitos
- Cuenta de Telegram **dedicada**, miembro del grupo.
- `api-id` y `api-hash` en `[telethon-settings]`.
- Login único, por terminal (el código no se puede escribir por Telegram):
  ```sh
  uv run python -m verificador_bot.login
  ```
  En Docker:
  ```sh
  docker compose -f docker/docker-compose.yaml run --rm -it --entrypoint python bot -m verificador_bot.login
  ```
- El fichero de sesión da acceso completo a esa cuenta. Debe quedar en `data/`
  (ignorado por git), nunca en la imagen, con `chmod 600`.

### Flujo de una campaña
1. Anunciar a los miembros que usen `/verificar` en privado.
2. Pulsar **Avisar no verificados** en el panel.
3. Cada usuario avisado tiene `verification-grace-seconds` segundos; después la
   expulsión automática le retira del grupo si no se ha verificado.

## Docker
Imagen definida en `docker/Dockerfile` (target `final`), con
`docker/docker-compose.yaml`.

```sh
docker compose -f docker/docker-compose.yaml build
docker compose -f docker/docker-compose.yaml up -d
docker compose -f docker/docker-compose.yaml logs -f
docker compose -f docker/docker-compose.yaml down
```

Volúmenes desde el host:
- `../config` → `/app/config` (solo lectura): `config.toml`.
- `../docs` → `/app/docs` (solo lectura): listado TXT.
- `../data` → `/app/data`: base SQLite y sesión de Telethon. Es la única ruta
  escribible (FS de solo lectura).

Requisitos en el host:
- `data/` debe existir y ser escribible por uid 1000 (el contenedor corre como
  `1000:1000`): `mkdir -p data && sudo chown 1000:1000 data`.
- `data-dir` debe quedarse en `data`.
- Con webhook: descomentar `ports` en el compose y poner
  `webhook-listen = "0.0.0.0"` en `config.toml`. Con polling no hacen falta
  puertos.

## Límites
- Los datos del listado son públicos (nombre y 4 cifras). Quien tenga el PDF
  podría suplantar a otra persona. Mitigación: una cuenta por entrada y revisión
  manual de conflictos por un admin.