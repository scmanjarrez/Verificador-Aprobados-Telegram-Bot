# Verificador de aprobados

Bot de Telegram que genera una invitación personal al grupo cerrado de aprobados
para cada persona del listado oficial (TXT convertido desde el PDF del INAP/BOE).
La identidad no la comprueba el bot: la verificación con certificado digital FNMT
la hace la web, que es responsabilidad de otra persona.

## Flujo
1. El listado (`docs/aprobados.txt`, una persona por línea: `NOMBRE|DDDD`) está en
   el servidor.
2. Un admin envía `/enlaces` al bot por privado. El bot crea **un enlace de
   invitación por persona** (solicitud de unión) y genera `aprobados-enlaces.txt`
   con formato `NOMBRE;CIFRAS;URL`, guardado en la carpeta de datos del servidor
   (junto a la base SQLite, permisos 0600). El admin recibe por privado solo un aviso
   con el recuento; el TXT no se envía por Telegram.
3. El admin recoge el TXT del servidor y se lo pasa por privado a la persona de la
   web, que lo carga. El usuario valida su identidad en la web y recibe su enlace
   personal.
4. El usuario abre su enlace y envía la solicitud de unión al grupo. El bot:
   - **aprueba** si el enlace no se ha usado antes; ata el enlace al `user_id` y
     lo revoca;
   - **declina** si el enlace ya está ligado a otra cuenta, y avisa a los admins
     por privado.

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

## Método offline (justificante IPS)
Alternativa a la web FNMT para quien no tiene certificado digital pero sí el
justificante de inscripción IPS (modelo 790, PDF firmado por el sello de la AEAD,
descargado íntegro del correo del IPS o desde ips.redsara.es). Reutiliza el
mismo enlace personal de cada persona.

Flujo en 4 pasos:
1. El usuario abre un caso dentro del bot: pulsa «🙋 No tengo certificado 🙋» en
   `/start` y describe su caso (ver «Tickets de soporte»). Un admin lo acepta y el
   bot envía al usuario un código de un solo uso (8 caracteres) con un botón
   `/offline CÓDIGO`. Un admin también puede generar el código a mano con `/codigo`.
2. El usuario, por privado, envía `/offline CÓDIGO` al bot. El bot responde con el
   botón «➡️ Abrir verificador ⬅️».
3. En la web offline, el usuario elige su PDF. La validación se hace en el navegador
   y, si es correcta, el botón «Volver a Telegram» abre el bot con `/start off_…`.
4. El bot comprueba el código y la persona del listado, y envía al usuario su
   enlace personal. Desde ahí sigue el flujo normal (solicitud de unión al grupo).

Un código caduca a los `code-ttl-seconds`, se usa una sola vez y queda atado a la
cuenta que lo canjeó. Si el admin o el usuario ven un código de otra cuenta, el bot
rechaza y avisa a los admins.

### Privacidad del método offline
- El PDF y el DNI completo **nunca salen del navegador**.
- El bot recibe solo un hash (`h`) de nombre y cifras, y un `mac` que prueba que el
  código lo generó un admin. No recibe ningún otro dato del justificante.
- La web no contiene el listado ni el `pepper`.
- La web declara CSP `connect-src 'none'`: no puede enviar nada por red; el token
  viaja solo por el enlace `t.me` que pulsa el usuario.

### Límites del modelo de confianza
- La clave de firma de la web (`code-key`) está en el JavaScript publicado. Con las
  DevTools se podría falsificar el token. Aceptado: se confía en la buena fe del
  usuario y en el filtro humano (el admin entrega el código tras mirar el caso).
- No se comprueba si IPS permite editar NIF o nombre en el justificante.
- Doble entrada imposible: un enlace por persona, atado a la primera cuenta que lo
  usa (FNMT u offline).
- Rotación de certificados: el sello de la AEAD y la CA intermedia caducan entre
  2028 y 2030. Al rotarlos hay que actualizar `web-offline/public/certs/` y
  reconstruir la web.
- Si cambia `code-key` hay que reconstruir y redesplegar la web: el bot y la web
  deben usar el mismo secreto.
- Las personas inscritas en papel no tienen justificante: solo FNMT o caso manual.

### Cómo usar la web
Para el usuario final:
1. Pulsar «🙋 No tengo certificado 🙋» en `/start` y describir el caso. Cuando un admin lo
   acepte, el bot envía el código y los pasos (ver «Tickets de soporte»).
2. Enviar `/offline CÓDIGO` al bot por privado y pulsar «➡️ Abrir verificador ⬅️». La web
   solo funciona desde ese botón (lleva el `#c=…`); abrirla a mano no sirve.
3. Elegir el justificante PDF de inscripción IPS: el firmado, sin editar ni reescanear.
4. Si todo va bien, pulsar «Volver a Telegram». Se abre el bot con `/start off_…` y
   el bot envía el enlace personal.
5. Abrir el enlace y solicitar unirse al grupo.

Errores comunes:
- PDF modificado o sin firma.
- Convocatoria, cuerpo o forma de acceso distintos a los de la web.
- Código caducado o ya usado.
- La persona no aparece en el listado: hablar con un admin.

Para admins: el canje requiere haber ejecutado `/enlaces` antes. Sin enlace generado
para esa persona, el canje falla y se avisa.

## Tickets de soporte
Canal para quien no tiene certificado digital y pide el método offline, sin salir
del bot. Solo está activo si `offline-settings.web-url` está configurada.

Flujo:
1. El usuario pulsa «🙋 No tengo certificado 🙋» en `/start` y escribe su
   descripción en un único mensaje de texto (sin DNI ni PDF). El bot envía a todos
   los admins una tarjeta del caso con los botones de decisión.
2. Un admin decide desde su tarjeta, o desde `/tickets` (en su teclado aparece como
   botón): un menú con un botón por caso abierto (⏳ pendiente, ✅ aceptado, ⌛ código
   caducado). Al pulsar uno se abre su tarjeta en el mismo mensaje, con el botón
   «« Lista» para volver. Desde la tarjeta elige:
   - **✅ Aceptar y generar código**: el bot genera el código, lo ata a la cuenta
     del usuario y le envía los pasos con el botón `/offline CÓDIGO`. El admin recibe
     confirmación con el código por si hay que entregarlo por otra vía.
   - **❌ Rechazar**: el usuario recibe un aviso fijo y no puede abrir otro caso
     durante 24 horas.
3. En cuanto un admin decide, el bot **borra la tarjeta de los demás admins**, así
   solo quedan avisos de casos sin asignar. Al admin que decidió le queda su tarjeta
   marcada como aceptada o rechazada.
4. Al canjear el código con `/offline`, el caso se cierra solo. Si ya no hace falta
   (p. ej. se verificó a mano), cualquier admin puede cerrarlo con **🔒 Cerrar ticket**
   en la tarjeta del caso aceptado. Así el usuario queda libre y no se borra el código,
   que caduca por su cuenta.
   Si el código de un caso aceptado caduca antes de canjearse, `/tickets` marca el
   caso con ⌛ y su tarjeta con «⌛ Código caducado» y añade el botón **🔁 Nuevo código**: genera otro
   código ligado al mismo caso, lo envía al usuario con los pasos y el caso sigue
   abierto hasta que se canjee. No se puede renovar un código que sigue vigente.

Reglas:
- Un caso abierto por usuario. Mientras esté abierto, el resto de mensajes del usuario
  no se guardan. Tras cerrarse (ya tiene su enlace) no puede abrir otro.
- Texto de hasta 1000 caracteres. Las fotos, documentos u otros adjuntos no se aceptan.
- No hay conversación admin-usuario: los avisos al usuario son fijos.
- Los admins que nunca pulsaron `/start` al bot no pueden recibir tarjetas (se registra
  el fallo y se sigue con el resto). `/tickets` muestra los casos que
  siguen abiertos (hasta 10).
- Los casos **no caducan solos**: un caso pendiente espera hasta que un admin lo decida y
  uno aceptado hasta que se canjee el código o un admin lo cierre. Un código caducado
  no cierra el caso: hay que renovarlo o cerrarlo.
- La tarjeta de un caso aceptado muestra quién lo aceptó.
- Los códigos de casos aceptados caducan como cualquier código offline. Si caducan
  antes de canjearse, el admin lo ve marcado en `/tickets` y puede renovarlo con
  **🔁 Nuevo código**.

## Comandos

| Comando | Dónde | Función |
|---|---|---|
| `/start` | privado | Muestra el texto de bienvenida y el botón «Verificar mi identidad», que enlaza a `verification-url` (sin botón si no está configurada). |
| `/ayuda` | cualquier chat | Lista los comandos disponibles. |
| `/fuente` | cualquier chat | Muestra el botón «Código fuente (GitHub)». |
| `/estado` | privado, admins | Enlaces generados, usados y sin usar, y los casos de soporte pendientes, aceptados, rechazados y cerrados. |
| `/enlaces` | privado, admins | Genera los enlaces que falten, guarda el TXT en el servidor y avisa del recuento (el TXT no se envía al chat). Si ya hay un enlace guardado por cada persona del listado, responde que ya están generados y no hace nada. |
| `/codigo` | privado, admins | Genera un código offline de un solo uso (ver «Método offline»). |
| `/tickets` | privado, admins | Muestra un menú con los casos de soporte abiertos; cada botón abre la tarjeta del caso para aceptarlo, rechazarlo, cerrarlo o renovar su código (ver «Tickets de soporte»). |
| `/offline CÓDIGO` | privado | Canjea un código offline y devuelve el botón para abrir el verificador. Acepta el código con guion (`K7QM-2XPA`) y en minúsculas. |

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
- El texto que el usuario escribe en un caso de soporte se guarda en la base solo
  mientras el caso está abierto. Al cerrarlo (canje) o rechazarlo se borra. Quedan
  solo metadatos (id, usuario, estado, fechas, admin y código). La tarjeta que reciben
  los admins incluye el texto del caso; se borra del chat de los demás admins al
  decidir.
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
| `admin-ids` | Lista de IDs de usuario admin. Usan `/enlaces` y `/estado` por privado y reciben los avisos (deben haber pulsado `/start` al bot una vez). |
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

**`[offline-settings]`** (opcional; sin `web-url` el método offline queda desactivado)

| Clave | Por defecto | Descripción |
|---|---|---|
| `web-url` | `""` | URL de la web offline (p. ej. la de GitHub Pages). Vacío = `/codigo` y `/offline` responden que no está disponible. |
| `code-key` | - | Secreto compartido con la web. Mínimo 32 caracteres. Debe ser idéntico al secreto `CODE_KEY` de GitHub. |
| `code-ttl-seconds` | `86400` | Validez de cada código, en segundos. |

Ejemplo mínimo:

```toml
[bot-settings]
verification-url = "https://verificar.example.com"

[telegram-settings]
token = "123456:ABC..."
admin-ids = [123456789]
group-id = -1001234567890

[roster-settings]
convocatoria = "Convocatoria 2026"
pepper = "cadena-secreta-larga-aleatoria"
```

## Configuración de Telegram

**Bot y admins**
1. Crear el bot con @BotFather y poner su token en `token`.
2. Poner los IDs de los admins en `admin-ids`.
3. Cada admin debe abrir el chat privado con el bot y pulsar `/start` una vez.
   Telegram no permite que un bot escriba primero: sin ese paso no recibirán los
   avisos (p. ej. el de enlace ya usado) ni podrán usar `/enlaces` y `/estado`.
4. El bot del `token` debe ser **administrador del grupo**. Si no, el log muestra
   `could not register bot commands: Chat not found`. Comprobar que el token es el
   correcto: un bot distinto en desarrollo y en producción es la causa típica.

**Grupo cerrado de aprobados**
1. Crear un grupo nuevo, **sin enlace público**: no asignar nombre de usuario
   al grupo y no crear enlaces de invitación genéricos.
2. Quitar a los miembros normales el permiso de invitar usuarios.
3. Añadir el bot como administrador con el permiso "Invitar usuarios" y
   "Eliminar mensajes" (este último si `clean-service-messages = true`).
4. Usar el ID del grupo en `group-id`.

Cada enlace se crea con solicitud de unión: el bot solo aprueba la solicitud de la
persona a la que se ató el enlace. Un enlace reenviado a otra persona no sirve.

## Despliegue de la web offline
### Qué hay que modificar

| Qué | Dónde | Valor |
|---|---|---|
| Nombre de usuario del bot (sin @) | `web-offline/public/config.json` → `botUsername` | Obligatorio. |
| Año / cuerpo / forma de acceso a validar | `config.json` → `year`, `body`, `access` | Por defecto 2025, «GESTIÓN DE SISTEMAS E INFORMÁTICA», `L`. Cambiar si cambia la convocatoria. |
| Secreto compartido | Secreto de Actions `CODE_KEY` y `offline-settings.code-key` | Idénticos, ≥ 32 caracteres aleatorios. |
| URL de la web | `offline-settings.web-url` en `config/config.toml` | La de Pages. Vacío desactiva el método. |
| Certificados FNMT | `web-offline/public/certs/` | Solo al rotar (2029-2030). |
| Rama que despliega | `.github/workflows/web-offline.yml` → `branches` | `master` por defecto. |

Tras cualquier cambio en `web-offline/` la web se redespliega sola con un push. Tras
cambiar `config/config.toml` hay que reiniciar el bot.

La web está en `web-offline/` y se publica con GitHub Pages mediante GitHub Actions
(un push que toque `web-offline/` la despliega).

Stack: Vite + Vue 3 + Tailwind 4, en `web-offline/`. La CSP va en la meta de
`index.html` (Pages no permite cabeceras).

1. En el repositorio, crear el secreto de Actions `CODE_KEY` con el mismo valor que
   `offline-settings.code-key`.
2. Poner el nombre de usuario del bot en `web-offline/public/config.json`, campo
   `botUsername` (sin `@`).
3. Activar Pages en Settings → Pages con la fuente «GitHub Actions».
4. Poner la URL resultante en `offline-settings.web-url` y reiniciar el bot.

Desarrollo y pruebas:

```sh
cd web-offline && pnpm install && pnpm dev     # servidor de desarrollo
cd web-offline && pnpm test                    # pruebas
cd web-offline && CODE_KEY=… pnpm build        # build (CODE_KEY = code-key)
```

Cambiar `code-key` obliga a reconstruir y redesplegar la web. Cambiar el año, el
cuerpo o el certificado también, y se hace en `public/config.json` o `public/certs/`.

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
