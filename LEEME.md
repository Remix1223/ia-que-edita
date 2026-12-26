# Luna · Editor de video con asistente IA

## Instalar (Windows)
```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```
- Necesitas **ffmpeg** instalado (o `pip install imageio-ffmpeg`).
- Copia `.env.example` a `.env` y pon como mínimo tu `GROQ_API_KEY`.
- Fuentes que falten (una vez, con internet): `python -m tools.fuentes`

## Ejecutar
```
python main.py
```
Manda un video con el clip 📎 (también gameplay sin editar: Minecraft, Fortnite, GTA…). Luna lo mira,
te pregunta si lo quieres con letra o sin letra, te recomienda la música que mejor le pega (con la razón),
te enseña previews y lo renderiza. En gameplay se queda con los mejores momentos y quita lo aburrido.

## Qué hay
- `main.py`: la ventana (chat, micrófono, voz, música).
- `llm_handler.py`: el cerebro: entiende lo que pides y llama al editor.
- `tools/editor_video.py`: el motor de edición (cortes, subtítulos, zooms, música, stickers, efectos).
- `tools/efectos_video.py`: golpes, cámara lenta, destellos y visión por IA.
- `tools/asistente_edicion.py`: el asistente que pregunta y enseña previews.
- `tools/modo_amv.py`, `tools/estilo_frases.py`: estilos AMV al ritmo y frases clave.
- `tools/dj.py`: el DJ: analiza el video y elige la música que mejor le pega (tu carpeta, Jamendo o generada).
- `tools/recomendar_musica.py`: si no dices canción, 3 distintas para ESE video (y 3 latinas con «Algo latino»), comprobadas en YouTube sin bajar nada (1 petición como mucho).
- `tools/preguntas.py`: responde tus preguntas sobre la música, el video y la edición con datos reales, sin tocar el proyecto.
- `tools/ritmos.py`: música hecha por código sin derechos: phonk, trap, electro, dembow, bachata y lofi.
- `tools/musica.py`, `tools/sfx.py`, `tools/stickers.py`: música, sonidos y GIFs.
- `clipping/`: saca clips verticales de streams y videos largos (botón 🎬 Clipping).

Carpetas que se crean solas junto a `main.py`: `videos/`, `musica/`, `gifs/`, `minivideos/`, `videos_generados/`.
