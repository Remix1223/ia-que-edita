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

### Antes de editar
Mandas un video y Luna te pregunta, de una en una y solo lo que no hayas dicho: qué edito (lo mejor, completo o una parte),
cuánto dura, el estilo y la música. Con «lo mejor» te enseña los momentos elegidos para que quites o cambies.
La música sale por secciones (Para tu video, Phonk, Reggaetón y más estilos), es de los últimos 3 años (salvo que pidas
clásicos) y ▶️ Escuchar suena en el reproductor de la izquierda sin bajar nada. Solo «Usar» la descarga.
Tu cuota de IA: pregúntale «¿cuánta cuota me queda?».

### Tendencias con fotos
Manda fotos (JPG o PNG) con 📎, sin video. «Antes y después» (glow up): la foto de antes con tu etiqueta en un rectángulo negro
y fuego abajo; en el drop de la canción entra la de ahora con destello y zoom lento (11 s, vertical). «Fotos al ritmo»: de 2 a 20
fotos que cambian con el beat. La etiqueta la escribes tú. Después puedes decir «cambia la etiqueta», «cambia el orden» u «otra música».
Para un letrero también en la segunda foto: «en la segunda que diga «yo hoy»».
Las fotos no se mandan a ninguna IA.

### YouTuber con tarjetas (Motion YouTuber)
Con un video tuyo hablando: subtítulos de una palabra (amarillo, verde y celeste, con contorno negro), el número que dices sube en una
tarjeta («13,690 suscriptores»), el icono de la red que nombras entra con rebote y la palabra de la que más hablas sale como título.
Si nombras algo que se puede ver («explosión», «dinero») mete una imagen corta: primero busca un archivo tuyo que se llame así
(en `videos/`, `imagenes/`, `gifs/` o lo que mandes por el chat) y si no hay, una foto de dominio público. A internet solo sale esa palabra.

### Explicativo con motion graphics
Botón «📊 Video explicativo» o «hazme un video explicando por qué el cielo es azul». Dale un tema, tu guion («guion: …») o un video tuyo
hablando (hasta 2 minutos). Luna escribe el guion y elige una escena para cada frase (1 petición a la IA), te lo enseña y espera tu «✅ Hazlo así».
Escenas: título gigante, número que sube, barra de búsqueda, mapa de puntos, cuadrícula, texto sobre una imagen, frase animada, tú hablando
y llamada a la acción. La IA solo elige y rellena: no escribe animaciones. Un tema o un guion llevan voz gratis (necesita internet); con tu video, tu voz.
Después: «en la 3 pon un mapa de México» (1 petición; solo se redibuja lo que cambia), «otro color», «otra música», o manda una foto y di «en la 2».
Los datos los escribe la IA: compruébalos antes de publicar. Dibujar unos 35 s de video tarda varios minutos en una PC modesta.

### Usar un video como ejemplo
Manda un video de ejemplo (📎 o link de TikTok, Instagram o YouTube) y el tuyo, y dile «edita el mío como este».
Luna te cuenta qué entendió, te pregunta «¿Lo hago así?», edita, compara su edit con el ejemplo y lo corrige.
También: «solo el ritmo de este», «el texto como este otro», «como el ejemplo pero con otra música», «con la misma
canción». Al final puedes guardarlo como estilo y usarlo después: «hazlo con mi estilo <nombre>».
Solo copia la forma (ritmo, color, texto, efectos): nunca sus imágenes, textos, @usuario, marcas de agua ni logos.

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
- `tools/flujo_inicio.py`: las preguntas de antes de editar y que el edit respete lo que elegiste.
- `tools/flujo_fotos.py`: las tendencias con fotos.
- `tools/flujo_explicativo.py`: el explicativo (guion, escenas, voz). `tools/mapas.py`: los mapas de puntos (Natural Earth, dominio público).
- `tools/escenas.py`, `remotion/src/escenas/`: la biblioteca de escenas animadas (un `.mp4` por escena, con caché).
- `tools/motion.py`, `remotion/src/Motion.tsx`: los gráficos del Motion YouTuber. `tools/apoyo.py`: las imágenes de apoyo (lista revisada en `tools/datos/apoyo.json`; si falta algo, Wikimedia Commons y Openverse, de una en una y respetando sus pausas).
- `tools/ejemplo.py`, `tools/flujo_ejemplo.py`: analiza un video de ejemplo y edita el tuyo igual (los estilos que guardas van a `plantillas/`).
- `tools/medir_referencia.py`: mide un video cuadro por cuadro (cortes, color, zooms…); si es una grabación de CapCut, solo la vista previa.
- `tools/ritmos.py`: música hecha por código sin derechos: phonk, trap, electro, dembow, bachata y lofi.
- `tools/musica.py`, `tools/sfx.py`, `tools/stickers.py`: música, sonidos y GIFs.
- `clipping/`: saca clips verticales de streams y videos largos (botón 🎬 Clipping).

Carpetas que se crean solas junto a `main.py`: `videos/`, `musica/`, `gifs/`, `minivideos/`, `videos_generados/`.
