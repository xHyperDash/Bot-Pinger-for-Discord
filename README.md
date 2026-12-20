# Bot Contador de Palabras para Discord

Bot de Discord en Python que cuenta automáticamente cuántas veces los miembros de un servidor dicen una o varias palabras objetivo (configuradas exclusivamente por el dueño del bot en `.env`) y guarda los conteos de forma persistente en **SQLite**. Cuando el conteo en vivo alcanza un múltiplo de `100` (`100`, `200`, `1100`, etc., configurable con `ANNOUNCE_EVERY`), el bot envía un aviso al canal.

## Estructura del proyecto

```text
.
├── .env.example          # Plantilla de variables de entorno
├── .gitignore
├── Dockerfile            # Contenedor listo para VPS / Oracle Cloud
├── README.md
├── main.py               # Punto de entrada para hosts que ejecutan `python main.py`
├── requirements.txt
├── src/
│   ├── __init__.py
│   ├── bot.py            # Cliente Discord y comandos (/top, /total, /conteo, /ayuda)
│   ├── config.py         # Carga y validación de configuración desde .env
│   ├── counter.py        # Detección de palabra (también dentro de otras; ignora mayúsculas y tildes opcionalmente)
│   ├── database.py       # Persistencia en SQLite (modo WAL, consultas por servidor y usuario)
│   ├── fireboard.py      # Embeds, enlaces desplegables y detección del emoji de fuego
│   └── main.py           # Lógica principal de arranque
└── tests/
    ├── test_bot.py
    ├── test_config.py
    ├── test_counter.py
    ├── test_database.py
    ├── test_fireboard.py
    └── test_fireboard_bot.py
```

## Comandos disponibles

Todos los comandos funcionan tanto como **Slash Commands** (`/`) como con **prefijo** (`!` por defecto):

- `/top [cantidad]` o `!top [cantidad]`: muestra el ranking de usuarios que más han dicho la palabra y el total acumulado en el servidor.
- `/conteo [usuario]` o `!conteo [@usuario]`: sin usuario muestra el total general del servidor; pasando un usuario muestra cuántas veces lo dijo y su porcentaje sobre el total.
- `/total` o `!total`: alias rápido para consultar el total general del servidor.
- `/escanear [canal]` o `!escanear [#canal]`: *(exclusivo para IDs en `OWNER_IDS`)* recorre el historial de mensajes del servidor o de un canal específico sin duplicar conteos. Muestra el avance en el mismo mensaje con dos barras: una global por canales y otra del canal actual (porcentaje aproximado según el rango de mensajes), además de mensajes revisados y coincidencias.
- `/detener` o `!detener`: *(exclusivo para IDs en `OWNER_IDS`)* detiene el escaneo de historial en curso y guarda el progreso del lote actual para poder continuarlo después.
- `/ping @usuario [mensaje]` o `!ping @usuario [mensaje]`: *(dueños y usuarios en `PING_ALLOWED`)* menciona al usuario cada 3 segundos. Sin mensaje, envía solo la mención. Solo puede haber un ping activo en todo el bot: si otro usuario lo inicia, el anterior se detiene y se reemplaza. Se detiene solo a los 5 minutos o 100 mensajes.
- `/pingstop` o `!pingstop`: detiene el ping activo (lo puede detener quien lo inició o un dueño).
- `!remove [usuario_id] <cantidad>`: *(exclusivo para IDs en `OWNER_IDS`)* borra los últimos mensajes del canal. Sin ID borra los de todos los usuarios; con ID, solo los de ese usuario. Requiere permisos **Gestionar mensajes** y **Leer el historial**, y acepta hasta 500 mensajes por uso.
- `/ayuda` o `!ayuda`: lista los comandos disponibles.

> La(s) palabra(s) objetivo (`TARGET_WORD`, separadas por coma si son varias) solo se definen en `.env`; ningún usuario puede modificarlas desde Discord. La palabra se cuenta también cuando está pegada a otro texto (por ejemplo, `chamba` cuenta dentro de `michamba` o `chamba123`).

## Fireboard

Cuando un mensaje recibe **4 reacciones 🔥** (configurable con `FIREBOARD_THRESHOLD`), el bot lo publica en el canal configurado en `FIREBOARD_CHANNEL_ID` con:

- Una primera línea con el número actual de reacciones (`🔥 7`) y los enlaces del mensaje.
- Autor y avatar.
- Texto del mensaje.
- Canal de origen.
- **Videos adjuntos**: el bot descarga el primer video del mensaje (mp4, webm, mov o m4v) y lo vuelve a subir al post, para que se vea con el **reproductor nativo de Discord**.
- Primera imagen adjunta y enlaces al resto de adjuntos.
- Título y botón **“Ir al mensaje”** para saltar al mensaje original.

Los videos solo se re-suben si caben en `FIREBOARD_MAX_VIDEO_MB` (10 MB por defecto, `0` lo desactiva) y en el límite de subida del servidor. Si no caben o falla la subida, el post se publica igualmente y el video queda como enlace en el campo **Adjuntos**.

Los enlaces del mensaje original también se copian al texto del post (hasta 3) para que Discord intente generar su vista previa nativa. El contador vive en el texto y las actualizaciones solo editan ese texto, así que el video y las tarjetas no se pierden al subir o bajar reacciones.

Los enlaces envueltos en `<...>` o dentro de bloques de código se respetan y no se copian, porque así lo pidió el autor del mensaje.

Reglas:

- Si el mensaje baja de 4 reacciones, se retira del fireboard.
- Si vuelve a 4, se publica de nuevo.
- Si se borra el mensaje original, se borra también el post del fireboard.
- Se ignoran mensajes de bots, canales NSFW y el propio canal del fireboard.
- Solo cuentan las reacciones 🔥 (u `FIREBOARD_EMOJI`), no otros emojis.
- No se escanea historial: solo cuentan las reacciones nuevas mientras el bot está activo.
- El registro se guarda en SQLite, así que sobrevive a los reinicios.
- Las tarjetas de vista previa las genera Discord; algunos sitios (X, Instagram, Reddit) pueden no mostrar reproductor sin un servicio externo.

```env
FIREBOARD_CHANNEL_ID=1582603665342992516
FIREBOARD_THRESHOLD=4
FIREBOARD_EMOJI=🔥
FIREBOARD_MAX_VIDEO_MB=10
```

Permisos del bot en el canal del fireboard: **Ver canal**, **Enviar mensajes**, **Insertar enlaces**, **Adjuntar archivos** y **Leer historial**. En los canales de origen necesita **Ver canal** y **Leer historial**.


## Configuración

1. Crea un archivo `.env` a partir de `.env.example`:
   ```bash
   cp .env.example .env
   ```
2. Completa al menos `DISCORD_TOKEN` y `TARGET_WORD` (y `OWNER_IDS` si quieres usar `/escanear`).
3. En el **Discord Developer Portal**, activa el intent **Message Content Intent** (`Bot -> Privileged Gateway Intents -> Message Content Intent`).
4. Asegúrate de que el rol del bot tenga el permiso **Leer el historial de mensajes** (*Read Message History*) si usarás `/escanear`.

## Ejecución local

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -m src.main
# o también: python main.py
```

Para ejecutar las pruebas unitarias:

```bash
python -m unittest discover -s tests
```

## Despliegue gratis en Bot-Hosting.net (recomendado para empezar)

[Bot-Hosting.net](https://bot-hosting.net) ofrece un plan Free sin tarjeta con **256 MB de RAM**, **25% de CPU**, **512 MB de disco**, proceso 24/7 sin sleep y backups cada hora (24 h de historial). Es suficiente para este bot.

> ⚠️ El plan Free exige **renovar manualmente cada 4 días** desde el panel; si no lo haces, el deployment puede detenerse.

Pasos:

1. Crea una cuenta y un nuevo deployment (importando el repositorio de GitHub o subiendo un ZIP del proyecto).
2. En **Startup**, configura:
   - **Entry file**: `main.py`
   - **Python version**: `3.12`
3. Agrega las variables de entorno en el panel (no subas el archivo `.env`):
   - `DISCORD_TOKEN`
   - `TARGET_WORD` (varias palabras separadas por coma)
   - `COMMAND_PREFIX` (opcional, por defecto `!`)
   - `OWNER_IDS` (para `/escanear`)
   - `PING_ALLOWED` (usuarios que pueden usar `!ping`, además del dueño)
   - `FIREBOARD_CHANNEL_ID` (canal del fireboard; vacío lo desactiva)
   - `FIREBOARD_THRESHOLD`, `FIREBOARD_EMOJI`, `FIREBOARD_MAX_VIDEO_MB` (opcionales, por defecto `4`, `🔥` y `10`)
   - `ANNOUNCE_EVERY`, `TOP_LIMIT`, `IGNORE_ACCENTS`, `ALLOWED_CHANNEL_IDS` (opcionales)
4. Inicia el deployment y revisa la consola: debe instalar `requirements.txt`, crear `data/word_counts.db` y mostrar `Bot conectado como ...`.
5. Descarga el archivo `data/word_counts.db` de vez en cuando como copia de seguridad.

Si subes un ZIP, incluye `main.py`, `src/`, `requirements.txt`, `.env.example` y `README.md`; excluye `venv/`, `data/`, `.env`, `__pycache__` y `.git/`.

## Despliegue en Oracle Cloud (alternativa con VPS)

Oracle Cloud (**Always Free** VM Ubuntu/Oracle Linux) es una alternativa con más recursos y disco persistente, donde la base de datos SQLite (`data/word_counts.db`) se conserva entre reinicios, a diferencia de plataformas efímeras gratuitas (como Render Free) que borran los archivos locales al reiniciar el contenedor.

### Opción A: Con `systemd` (Ubuntu/Debian en Oracle Cloud)

1. Clona el repositorio en la VM y configura `.env`:
   ```bash
   sudo apt update && sudo apt install -y python3-venv python3-pip
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   nano .env
   ```
2. Crea el servicio `/etc/systemd/system/discord-word-counter.service`:
   ```ini
   [Unit]
   Description=Discord Word Counter Bot
   After=network-online.target
   Wants=network-online.target

   [Service]
   Type=simple
   User=ubuntu
   WorkingDirectory=/home/ubuntu/Bot-Pinger-for-Discord
   ExecStart=/home/ubuntu/Bot-Pinger-for-Discord/venv/bin/python -m src.main
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```
3. Activa e inicia el servicio:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now discord-word-counter
   sudo journalctl -u discord-word-counter -f
   ```

### Opción B: Con Docker (manteniendo SQLite persistente en volumen)

```bash
docker build -t discord-word-counter .
docker run -d \
  --name discord-word-counter \
  --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/data:/app/data" \
  discord-word-counter
```
