# Verificador de aprobados

Bot de Telegram que genera una invitación personal al grupo cerrado de aprobados
para cada persona del listado oficial (TXT convertido desde el PDF del INAP/BOE).
La identidad no la comprueba el bot: la verificación con certificado digital FNMT
la hace la web, que es responsabilidad de otra persona.

## Flujo
1. El listado (`docs/aprobados.txt`, una persona por línea: `NOMBRE|DDDD`) está en
   el servidor.
2. Un admin envía `/enlaces` en el chat de admins. El bot crea **un enlace de
   invitación por persona** (solicitud de unión) y genera `aprobados-enlaces.txt`
   con formato `NOMBRE;CIFRAS;URL`, guardado en la carpeta de datos del servidor
   (junto a la base SQLite, permisos 0600). El chat de admins solo recibe un aviso
   con el recuento; el TXT no se envía por Telegram.
3. El admin recoge el TXT del servidor y se lo pasa por privado a la persona de la
   web, que lo carga. El usuario valida su identidad en la web y recibe su enlace
   personal.
4. El usuario abre su enlace y envía la solicitud de unión al grupo. El bot:
   - **aprueba** si el enlace no se ha usado antes; ata el enlace al `user_id` y
     lo revoca;
   - **declina** si el enlace ya está ligado a otra cuenta, y avisa en el chat
     de admins.

El listado no se valida al arrancar: el bot lo lee y lo valida solo al ejecutar
`/enlaces`. Si una línea es inválida, el error aparece entonces, sin revelar su
contenido.

### Formato del TXT
Una línea por persona: `NOMBRE;CIFRAS;URL`. Ejemplo:
```
GARCIA LOPEZ, JUAN;1234;https://t.me/+AbCdEf123
```

**El TXT es sensible.** Contiene el nombre y las cifras del listado (público, pero
ligado a un enlace de acceso) y está en disco en el servidor. Compartirlo solo con
quien deba cargarlo en la web, borrarlo cuando ya no haga falta y no versionarlo.

## Comandos

| Comando | Dónde | Función |
|---|---|---|
| `/start` | privado | Muestra el texto de bienvenida y el botón «Verificar mi identidad», que enlaza a `verification-url` (sin botón si no está configurada). |
| `/ayuda` | cualquier chat | Lista los comandos disponibles. |
| `/fuente` | cualquier chat | Muestra el botón «Código fuente (GitHub)». |
| `/estado` | chat de admins | Enlaces generados, usados y sin usar. |
| `/enlaces` | chat de admins | Genera los enlaces que falten, guarda el TXT en el servidor y avisa del recuento (el TXT no se envía al chat). |

El menú de comandos se publica en Telegram al arrancar. El comando `/fuente` muestra
el botón «Código fuente (GitHub)», que enlaza a
https://github.com/scmanjarrez/Verificador-Aprobados-Telegram-Bot.

Generar enlaces es lento: Telegram limita su creación. La generación es
reanudable: los enlaces ya creados se reutilizan, así que si se interrumpe basta
con volver a enviar `/enlaces`. El progreso se informa cada 50 enlaces.

## Privacidad
- En la base SQLite solo se guardan: `HMAC-SHA256(pepper, nombre|cifras)` (clave
  del enlace), `user_id` cuando el enlace se usa y la URL del enlace. Sin `pepper`
  el HMAC no es reversible.
- El nombre no se guarda en la base de datos; solo se lee para generar el TXT.
- El TXT de enlaces (`aprobados-enlaces.txt`) se guarda en disco, en la carpeta de
  datos, con permisos 0600. No se envía por Telegram. Borrarlo cuando ya no haga falta.
- No se registran en logs los enlaces ni los datos de las personas.

## Configuración
Todo se define en `config/config.toml`, copiado de `config/config.toml.template`.
La configuración se lee al arrancar: reiniciar el bot tras editarla. Si falta el
fichero o un valor no es válido, el bot no arranca. `config/config.toml` contiene
secretos y no se versiona.

**`[bot-settings]`**

| Clave | Por defecto | Descripción |
|---|---|---|
| `log-level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` o `CRITICAL`. |
| `verification-url` | `""` | Enlace a la web de verificación que muestra `/start`. Opcional. |
| `clean-service-messages` | `true` | Borra en el grupo los avisos de entrada/salida (requiere "Eliminar mensajes"). |
| `use-webhooks` | `false` | `false` = polling; `true` = webhook. |
| `webhook-url` | - | URL pública HTTPS. Obligatoria si `use-webhooks = true`. |
| `webhook-listen` | `127.0.0.1` | Dirección local donde escucha el webhook. |
| `webhook-port` | `8080` | Puerto local del webhook. |
| `webhook-url-path` | `""` | Ruta añadida a `webhook-url`. Puede ser vacía. |
| `webhook-secret-token` | - | Opcional. Cabecera `X-Telegram-Bot-Api-Secret-Token`. |

**`[telegram-settings]`** (todas obligatorias)

| Clave | Descripción |
|---|---|
| `token` | Token del bot (@BotFather). |
| `admin-ids` | Lista de IDs de usuario admin. |
| `admin-chat-id` | ID del chat de admins (avisos y recuento de `/enlaces`). |
| `group-id` | ID del grupo cerrado de aprobados. |

**`[roster-settings]`**

| Clave | Por defecto | Descripción |
|---|---|---|
| `convocatoria` | - | Nombre de la convocatoria, usado en los mensajes. |
| `path` | `docs/aprobados.txt` | TXT del listado, una persona por línea (`NOMBRE\|DDDD`). |
| `pepper` | - | Secreto del HMAC. Mínimo 16 caracteres. |

**`[paths-settings]`** (opcional)

| Clave | Por defecto | Descripción |
|---|---|---|
| `data-dir` | `data` | Carpeta de datos de ejecución. |
| `database` | `<data-dir>/verificador.db` | Override de la ruta SQLite. |

Ejemplo mínimo:

```toml
[bot-settings]
verification-url = "https://verificar.example.com"

[telegram-settings]
token = "123456:ABC..."
admin-ids = [123456789]
admin-chat-id = -1009876543210
group-id = -1001234567890

[roster-settings]
convocatoria = "Convocatoria 2026"
pepper = "cadena-secreta-larga-aleatoria"
```

## Configuración de Telegram

**Bot y chat de admins**
1. Crear el bot con @BotFather y poner su token en `token`.
2. Crear un chat de admins aparte, añadir el bot y usar su ID en
   `admin-chat-id`. Poner los IDs de los admins en `admin-ids`.
3. El bot del `token` debe ser **miembro del chat de admins** y **administrador
   del grupo**. Si no, el log muestra `could not register bot commands: Chat not
   found` y no llegan avisos. Comprobar que el token es el correcto: un
   bot distinto en desarrollo y en producción es la causa típica.

> **Aviso:** en producción no usar el mismo chat para `admin-chat-id` y
> `group-id`. Los avisos de enlace reutilizado se publicarían en el grupo al que
> entra la gente. Que coincidan solo en pruebas.

**Grupo cerrado de aprobados**
1. Crear un grupo nuevo, **sin enlace público**: no asignar nombre de usuario
   al grupo y no crear enlaces de invitación genéricos.
2. Quitar a los miembros normales el permiso de invitar usuarios.
3. Añadir el bot como administrador con el permiso "Invitar usuarios" y
   "Eliminar mensajes" (este último si `clean-service-messages = true`).
4. Usar el ID del grupo en `group-id`.

Cada enlace se crea con solicitud de unión: el bot solo aprueba la solicitud de la
persona a la que se ató el enlace. Un enlace reenviado a otra persona no sirve.

## Instalación y ejecución local
Requisitos: Python 3.12 y [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp config/config.toml.template config/config.toml   # editar con los valores reales
uv run verificador-bot
```

## Despliegue con Docker
Un único servicio, `verificador-bot`, definido en `docker/docker-compose.yaml`.
Imagen de `docker/Dockerfile` (target `final`). No publica puertos: si se usa
webhook, el proxy debe alcanzar el contenedor.

```sh
docker compose -f docker/docker-compose.yaml build
docker compose -f docker/docker-compose.yaml up -d
docker compose -f docker/docker-compose.yaml logs -f
docker compose -f docker/docker-compose.yaml down
```

Tras actualizar el código en el VPS, reconstruir la imagen con
`docker compose -f docker/docker-compose.yaml up -d --build --remove-orphans`.
Si no, se sigue ejecutando una imagen vieja que puede pedir claves de configuración
ya eliminadas.

Volúmenes desde el host:
- `../config` → `/app/config` (solo lectura): `config.toml`.
- `../docs/aprobados.txt` → `/app/docs/aprobados.txt` (solo lectura): listado TXT.
- `../data` → `/app/data`: base SQLite. Es la única ruta escribible (FS de solo
  lectura).

Requisitos en el host:
- `data/` debe existir y ser escribible por uid 1000 (el contenedor corre como
  `1000:1000`): `mkdir -p data && sudo chown 1000:1000 data`.
- `data-dir` debe quedarse en `data`.
- Con webhook: poner `webhook-listen = "0.0.0.0"` en `config.toml` y enrutar
  `webhook-url` al puerto 8080 del contenedor. Con polling no hacen falta puertos.

## Límites
- Telegram limita la creación de enlaces de invitación: generar el listado completo
  lleva tiempo. Ver "Flujo" para reanudar.
- El bot no verifica identidades. Quien tenga el TXT y la web decide a quién se
  entrega cada enlace.
