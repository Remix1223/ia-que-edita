# Luna · Clipping

1. Copia la carpeta `clipping/` junto a `main.py` (al lado de `tools/`). Si quieres el botón «🎬 Clipping» dentro de Luna,
   reemplaza tu `main.py` por el que viene aparte (solo agrega un botón y un método `abrir_clipping`).
2. Instala:

       pip install -U yt-dlp chat-downloader websocket-client TikTokLive faster-whisper scikit-image numpy
       # opcional: pip install curl_cffi      (ayuda con Cloudflare en el chat de Kick)
       # ffmpeg debe estar instalado (o: pip install imageio-ffmpeg)

3. Revisa que todo esté bien:   `python -m clipping.diagnostico`
4. Probar solo el clipping:      `python -m clipping.panel`

## Qué hace
- Link o archivo -> **todos** los clips (auto: ~1 cada 3 min; 1 hora = 20) con miniatura, puntaje y razón.
- Directo en vivo: pega el link y toca Analizar. «Clipear automático» saca un clip cada vez que sube el audio o el chat.
  «Analizar lo grabado» une el buffer (5 a 120 min) y saca los mejores clips como en un video normal.
- Diseños verticales con vista previa en vivo, subtítulos palabra por palabra, título y hashtags por plataforma.
- Cámara automática: encuentra la cara del streamer para «Dividido» y centra «Enfoque».
- Con IA (tu GROQ_API_KEY): califica el potencial de cada clip y los ajusta a inicio/fin de frase.

## Chat por plataforma
| Plataforma | En vivo | Video grabado |
|---|---|---|
| YouTube | sí (chat-downloader) | sí |
| Twitch | sí | sí |
| Kick | sí (websocket-client; si falla pon `KICK_CHATROOM_ID` en el .env) | no |
| TikTok | sí (TikTokLive: comentarios y regalos) | no |

Sin chat, la detección usa audio, voz y movimiento.

## Si algo falla
Mira `clipping.log` (junto a main.py). Si falla una descarga, intenta actualizar yt-dlp y reintenta solo.
