# Asistente de Tienda - IA

## Instalación

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Copia `.env.example` a `.env` y llena tus API keys reales:
- `ANTHROPIC_API_KEY`: desde console.anthropic.com
- Credenciales de Meta: desde developers.facebook.com (ver comentarios en tools/meta_api.py)

## Ejecutar
```
python main.py
```

## Estado actual (qué falta completar tú)

- `tools/meta_api.py` → función `subir_a_hosting()`: debes conectar tu propio
  almacenamiento (S3, Cloudflare R2, o tu servidor Flask) para obtener URLs
  públicas de tus imágenes/videos antes de publicarlos.
- `tools/video_pipeline.py` → funciones `_generar_voz()` y `_renderizar_video()`:
  debes conectar tu TTS (ElevenLabs/edge-tts) y tu pipeline de moviepy existente
  (el mismo de tus videos de TSB/Justice).

Todo lo demás (ventana, chat con IA, tool calling, llamadas a Meta Graph API)
ya está funcional.

## Uso

Escribe en el chat cosas como:
- "genera un video de robux"
- "publica esta foto en instagram y facebook" (adjunta el archivo primero con el botón 📎)
- "sube esta foto a mi historia de instagram"

La IA detecta la intención y ejecuta la acción correspondiente.

## Convertir a .exe (opcional)

```
pip install pyinstaller
pyinstaller --onefile --windowed main.py
```
