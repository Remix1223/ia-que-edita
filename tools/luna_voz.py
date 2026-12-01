"""
Voz de Luna: te escucha y te habla.

ESCUCHAR: el micrófono se captura desde la ventana con Qt (sin instalar nada extra); aquí están
la detección de cuándo hablas y terminas, la conversión de audio y la transcripción con Whisper
(Groq, usa tu misma GROQ_API_KEY).

DOS MOTORES:
  1) OpenAI (de pago, centavos): es la MISMA familia de voces de ChatGPT: suena natural y fluida y
     acepta instrucciones de acento y de forma de hablar. Se activa SOLO con tener en tu .env:
         OPENAI_API_KEY=tu_clave
     Opcional:
         LUNA_VOZ_OPENAI=marin        (marin y cedar son las más naturales; mujer: marin, coral,
                                        nova, shimmer, sage)
         LUNA_ACENTO=...              (cambia la instrucción de acento/forma de hablar)
         LUNA_MOTOR=edge              (para forzar la voz gratis aunque tengas clave)
     Si falla, Luna vuelve sola a la voz gratis.
  2) edge-tts (gratis): voz de mujer colombiana (Salomé), con la hondureña (Karla) de respaldo.
     Es más "de locutora": no tiene acento paisa ni puede mezclar acentos.

Cambiar la voz gratis o el ritmo (opcional, en tu .env):
    LUNA_VOZ=es-HN-KarlaNeural        (otras: es-CO-SalomeNeural, es-MX-DaliaNeural,
                                        es-US-PalomaNeural, es-ES-ElviraNeural)
    LUNA_VELOCIDAD=-3%                (más negativo = más lenta)
    LUNA_TONO=+0Hz                    (mover el tono la hace sonar más artificial)
Para escuchar varias y elegir:  python probar_voces.py
"""
import asyncio
import collections
import hashlib
import io
import os
import re
import tempfile
import wave

import numpy as np
from dotenv import load_dotenv

load_dotenv()

VOCES_LUNA = ["es-CO-SalomeNeural", "es-HN-KarlaNeural", "es-MX-DaliaNeural",
              "es-US-PalomaNeural", "es-ES-ElviraNeural"]
VELOCIDAD = os.getenv("LUNA_VELOCIDAD", "-3%")
TONO = os.getenv("LUNA_TONO", "+0Hz")
VOLUMEN = "+0%"

ACENTO = os.getenv(
    "LUNA_ACENTO",
    "Acento: español paisa de Medellín, Colombia, con un toque cálido y cantadito de Honduras; "
    "sin exagerarlo. "
    "Personalidad: una mujer joven hablando por teléfono con un buen amigo, relajada, cercana y "
    "con buena energía. "
    "Ritmo: fluido y continuo, a velocidad de conversación real (ni lento ni de locutora); enlaza "
    "las frases sin cortes ni pausas largas entre ellas, como cuando uno habla sin pensarlo mucho. "
    "Entonación: variada y expresiva, subiendo y bajando de forma natural, con énfasis suave en las "
    "palabras importantes; las preguntas suenan a pregunta de verdad. "
    "Evita: tono de lectura, de anuncio o de robot.")
VOZ_OPENAI = os.getenv("LUNA_VOZ_OPENAI", "marin")
MODELO_OPENAI = os.getenv("LUNA_MODELO_OPENAI", "gpt-4o-mini-tts")

# ----------------------------------------------------------------------------
# Escuchar: detectar tu frase, convertir el audio y transcribirlo
# ----------------------------------------------------------------------------

SR = 16000
BLOQUE = 1600                    # 0.1 s
# Segundos de silencio tras tu última palabra para dar la frase por terminada y enviarla
# (más bajo = más rápido, pero te puede cortar si haces pausas al hablar). En el .env: LUNA_SILENCIO=0.4
try:
    SILENCIO_BASE = max(0.2, float(os.getenv("LUNA_SILENCIO", "0.4")))
except ValueError:
    SILENCIO_BASE = 0.4
MODELO_VOZ_A_TEXTO = "whisper-large-v3-turbo"
SESGO = ("Luna, hazme un video de Robux, diamantes de Free Fire, Game Pass de Xbox, PlayStation, "
         "Spotify, Discord Nitro, fondo negro, fuego azul, letra futurista, stickers, ponme música, "
         "no me gusta, edítalo.")
ALUCINACIONES = ("amara", "subtitulos", "subtítulos", "gracias por ver", "suscribete", "suscríbete",
                 "thanks for watching")

DIAG = {}          # datos de la última escucha (pico, umbral, voz, hablo) para explicar fallos


class DetectorHabla:
    """
    Recibe bloques de 0.1 s (int16, 16 kHz) y decide cuándo empezaste y terminaste de hablar.
    estado: "esperando" -> "hablando" -> "listo" (hay frase) | "nada" (no dijiste nada).
    - El silencio que cierra la frase es corto si dijiste algo breve (0.6 s) y un poco más largo si
      hablaste mucho (hasta 1 s), para no cortarte a mitad de una oración.
    - Un golpe o un chasquido (menos de 0.35 s de voz) se ignora y sigue escuchando.
    """

    def __init__(self, espera_inicio=20.0, silencio_fin=None, max_seg=28.0):
        self.espera_inicio, self.silencio_fijo, self.max_seg = espera_inicio, silencio_fin, max_seg
        self.previo = collections.deque(maxlen=6)      # 0.6 s antes de empezar a hablar
        self.grabado, self.ruido = [], []
        self.hablando = False
        self.t = self.silencio = self.voz_total = self.pico = 0.0
        self.umbral = 120.0
        self.idx_ult_voz = 0
        self.estado = "esperando"

    def _fin_silencio(self) -> float:
        if self.silencio_fijo is not None:
            return self.silencio_fijo
        return SILENCIO_BASE + min(0.25, self.voz_total * 0.05)

    def alimentar(self, b) -> float:
        """Procesa un bloque y devuelve el nivel (0 a 1) para animar el orbe."""
        if self.estado in ("listo", "nada"):
            return 0.0
        b = np.asarray(b, dtype=np.int16).reshape(-1)
        rms = float(np.sqrt(np.mean(b.astype(np.float32) ** 2))) if b.size else 0.0
        self.pico = max(self.pico, rms)
        dur = b.size / SR
        self.t += dur
        nivel = min(1.0, rms / 1800.0)
        if len(self.ruido) < 5:                 # primeros 0.5 s: ruido de fondo (el MÍNIMO, así
            self.ruido.append(rms)              # no importa si ya empezaste a hablar)
            self.umbral = min(1500.0, max(90.0, min(self.ruido) * 2.8))
            self.previo.append(b)
            return nivel
        if not self.hablando:
            self.previo.append(b)
            if rms > self.umbral:
                self.hablando, self.estado = True, "hablando"
                self.grabado, self.voz_total, self.silencio = list(self.previo), dur, 0.0
                self.idx_ult_voz = len(self.grabado)
            elif self.t > self.espera_inicio:
                self._cerrar(False)
        else:
            self.grabado.append(b)
            if rms > self.umbral * 0.7:
                self.silencio = 0.0
                self.voz_total += dur
                self.idx_ult_voz = len(self.grabado)
            else:
                self.silencio += dur
            if self.t >= self.max_seg:
                self._cerrar(True)
            elif self.silencio >= self._fin_silencio():
                if self.voz_total < 0.35:       # fue un golpe o un clic: se ignora y sigue escuchando
                    self.hablando, self.estado = False, "esperando"
                    self.grabado, self.silencio, self.voz_total = [], 0.0, 0.0
                    self.previo.clear()
                else:
                    self._cerrar(True)
        return nivel

    def _cerrar(self, hablo: bool):
        DIAG.update(pico=self.pico, umbral=self.umbral, voz=self.voz_total, hablo=hablo)
        self.estado = "listo" if (hablo and self.voz_total >= 0.35 and self.grabado) else "nada"

    def audio(self):
        """El audio de tu frase, sin el silencio del final (así se transcribe más rápido)."""
        if self.estado != "listo":
            return None
        return np.concatenate(self.grabado[: self.idx_ult_voz + 2])


def detectar_habla(bloques, parar=None, on_nivel=None, **kw):
    """Versión para flujos de bloques (se usa en pruebas): devuelve el audio de UNA frase o None."""
    det = DetectorHabla(**kw)
    for b in bloques:
        if parar is not None and parar.is_set():
            return None
        n = det.alimentar(b)
        if on_nivel:
            on_nivel(n)
        if det.estado in ("listo", "nada"):
            break
    return det.audio()


class ConversorPCM:
    """Convierte lo que entrega el micrófono (cualquier formato) a int16, mono, 16 kHz."""

    ANCHO = {"int16": 2, "float32": 4, "int32": 4, "uint8": 1}

    def __init__(self, canales: int, tasa: int, formato: str):
        if formato not in self.ANCHO:
            raise ValueError(f"Formato de audio no soportado: {formato}")
        self.canales, self.tasa, self.formato = max(1, canales), tasa, formato
        self.resto = b""
        self.cola = np.zeros(0, np.float32)

    def convertir(self, datos: bytes) -> np.ndarray:
        datos = self.resto + bytes(datos)
        marco = self.canales * self.ANCHO[self.formato]
        util = len(datos) // marco * marco
        self.resto = datos[util:]
        if util == 0:
            return np.zeros(0, np.int16)
        crudo = np.frombuffer(datos[:util], dtype={"int16": "<i2", "float32": "<f4", "int32": "<i4",
                                                   "uint8": "u1"}[self.formato])
        x = crudo.astype(np.float32)
        if self.formato == "int16":
            x /= 32768.0
        elif self.formato == "int32":
            x /= 2147483648.0
        elif self.formato == "uint8":
            x = (x - 128.0) / 128.0
        x = x.reshape(-1, self.canales).mean(axis=1)              # a mono
        if self.tasa != SR:                                       # a 16 kHz
            self.cola = np.concatenate([self.cola, x])
            paso = self.tasa / SR
            n_out = int((len(self.cola) - 1) / paso)
            if n_out <= 0:
                return np.zeros(0, np.int16)
            pos = np.arange(n_out) * paso
            x = np.interp(pos, np.arange(len(self.cola)), self.cola).astype(np.float32)
            self.cola = self.cola[int(n_out * paso):]
        return np.clip(x * 32767.0, -32768, 32767).astype(np.int16)


def a_wav(audio: np.ndarray) -> bytes:
    pico = int(np.abs(audio).max()) or 1
    if pico < 9000:                             # micrófono bajito: súbele el volumen (máx. 25x)
        audio = np.clip(audio.astype(np.float32) * min(25.0, 14000.0 / pico), -32767, 32767)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(audio.astype(np.int16).tobytes())
    return buf.getvalue()


def transcribir(client, wav: bytes) -> str:
    if client is None:
        raise RuntimeError("Para escucharte necesito tu GROQ_API_KEY en el archivo .env.")
    ultimo, r = None, None
    for modelo in (MODELO_VOZ_A_TEXTO, "whisper-large-v3"):
        try:
            r = client.audio.transcriptions.create(
                file=("voz.wav", wav), model=modelo, language="es", temperature=0.0, prompt=SESGO)
            break
        except Exception as e:  # noqa: BLE001
            ultimo = e
    if r is None:
        raise RuntimeError(f"Groq no me dejó transcribir tu voz: {ultimo}")
    texto = (getattr(r, "text", None) or str(r) or "").strip()
    bajo = texto.lower()
    print(f"[luna] te entendí: {texto!r}")
    if len(texto) < 2 or any(a in bajo for a in ALUCINACIONES) or SESGO[:38].lower() in bajo:
        return ""
    return texto


def explicar_silencio(mic: str = "tu micrófono") -> str:
    """Por qué no te oí, según lo que captó el micrófono en la última escucha."""
    pico = DIAG.get("pico", 0.0)
    if pico < 25:
        return (f"No me llega nada de sonido de {mic}. Puede estar silenciado, sin permiso en Windows o "
                "ser otro dispositivo. Prueba elegir otro en la lista «Micrófono» de la izquierda y toca "
                "«Probar».")
    return ("No te escuché hablar. Toca el micrófono cuando quieras. Si sí estabas hablando y no me llegó, "
            "quizá tu micrófono está muy bajito: súbele el volumen en Windows (Configuración → Sistema → "
            "Sonido → Entrada) o toca «Probar».")


# ----------------------------------------------------------------------------
# Ajustes que se recuerdan (micrófono elegido, volumen de la música)
# ----------------------------------------------------------------------------
RUTA_AJUSTES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "luna_config.json")


def cargar_ajustes() -> dict:
    try:
        import json
        with open(RUTA_AJUSTES, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def guardar_ajustes(**cambios):
    try:
        import json
        d = cargar_ajustes()
        d.update(cambios)
        with open(RUTA_AJUSTES, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


_EMOJIS = re.compile("[\U00010000-\U0010ffff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d]")


def texto_hablable(texto: str, max_car=560) -> str:
    """Versión corta y limpia para leer en voz alta (sin emojis, viñetas ni símbolos)."""
    lineas = [l.strip() for l in (texto or "").split("\n")]
    lineas = [l for l in lineas if l and not l.startswith(("•", "-", "*"))]
    t = " ".join(lineas)
    t = _EMOJIS.sub("", t)
    t = re.sub(r"[«»\"*_#`]", "", t)
    t = re.sub(r"\(ej:[^)]*\)", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > max_car:
        corte = max(t.rfind(". ", 0, max_car), t.rfind("? ", 0, max_car), t.rfind("! ", 0, max_car))
        t = t[: corte + 1] if corte > 60 else t[:max_car]
    return t


def _voces():
    pref = os.getenv("LUNA_VOZ")
    return ([pref] if pref else []) + [v for v in VOCES_LUNA if v != pref]


def usa_openai() -> bool:
    """OpenAI se usa solo con tener OPENAI_API_KEY (salvo que pongas LUNA_MOTOR=edge)."""
    if os.getenv("LUNA_MOTOR", "").strip().lower() == "edge":
        return False
    return bool(os.getenv("OPENAI_API_KEY"))


_SESION = None


def _sesion():
    """Una sola conexión reutilizada con OpenAI: evita el apretón de manos en cada frase."""
    global _SESION
    if _SESION is None:
        import requests
        _SESION = requests.Session()
    return _SESION


def sintetizar_openai(texto: str, ruta: str, voz=None, acento=None) -> str:
    """Voz con acento y forma de hablar pedidos por instrucción (OpenAI gpt-4o-mini-tts)."""
    voces = []
    for v in (voz or VOZ_OPENAI, "coral"):          # si la primera no está disponible, prueba coral
        if v not in voces:
            voces.append(v)
    ultimo = ""
    for v in voces:
        r = _sesion().post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {os.getenv('OPENAI_API_KEY')}"},
            json={"model": MODELO_OPENAI, "voice": v, "input": texto,
                  "instructions": acento or ACENTO, "response_format": "mp3"},
            timeout=60)
        if r.status_code == 200:
            with open(ruta, "wb") as f:
                f.write(r.content)
            return ruta
        ultimo = f"OpenAI respondió {r.status_code}: {r.text[:160]}"
        if r.status_code not in (400, 404, 422):     # clave mala, sin saldo, etc.: no sirve reintentar
            break
    raise RuntimeError(ultimo)


def dividir_texto(texto: str, primera=100, resto=240):
    """
    Parte el texto en 1 o varias frases para empezar a hablar enseguida (la primera sale rápido)
    mientras se prepara el resto. Así Luna no se queda callada esperando el audio completo.
    """
    frases = [f.strip() for f in re.split(r"(?<=[.!?…])\s+", texto.strip()) if f.strip()]
    partes, actual, limite = [], "", primera
    for f in frases:
        if actual and len(actual) + 1 + len(f) > limite:
            partes.append(actual)
            actual, limite = f, resto
        else:
            actual = f"{actual} {f}".strip()
    if actual:
        partes.append(actual)
    return partes or [texto.strip()]


def version_edge_tts() -> str:
    try:
        from importlib.metadata import version
        return version("edge-tts")
    except Exception:  # noqa: BLE001
        return "?"


def sintetizar(texto: str, carpeta=None) -> str:
    """Genera el mp3 con la voz de Luna y devuelve su ruta (con caché)."""
    import edge_tts
    carpeta = carpeta or os.path.join(tempfile.gettempdir(), "luna_voz")
    os.makedirs(carpeta, exist_ok=True)
    motor = "openai" if usa_openai() else "edge"
    firma = (f"{texto}|openai|{VOZ_OPENAI}|{ACENTO}" if motor == "openai"
             else f"{texto}|{VELOCIDAD}|{TONO}|{_voces()[0]}")
    ruta = os.path.join(carpeta, hashlib.md5(firma.encode()).hexdigest()[:16] + ".mp3")
    if os.path.exists(ruta) and os.path.getsize(ruta) > 800:
        return ruta
    errores = []
    if motor == "openai":
        try:
            sintetizar_openai(texto, ruta)
            if os.path.getsize(ruta) > 800:
                return ruta
        except Exception as e:  # noqa: BLE001
            errores.append(f"OpenAI: {e}")      # si falla, usa la voz gratis
    for i, voz in enumerate(_voces()):
        try:
            async def _go(v=voz):
                com = edge_tts.Communicate(texto, v, rate=VELOCIDAD, pitch=TONO, volume=VOLUMEN)
                await com.save(ruta)
            asyncio.run(_go())
            if os.path.exists(ruta) and os.path.getsize(ruta) > 800:
                return ruta
        except Exception as e:  # noqa: BLE001
            if i == 0:                          # las demás voces fallan igual: basta con la primera
                errores.append(f"edge-tts {version_edge_tts()} ({voz}): {e.__class__.__name__}: {e}")
            if "403" in str(e) or "handshake" in str(e).lower():
                break
    raise RuntimeError(" | ".join(errores) or "no se generó audio")


def explicar_error_voz(msg: str) -> str:
    """Traduce el error técnico de la voz a algo que se pueda arreglar."""
    m = (msg or "").lower()
    pasos = []
    if "openai" in m and ("401" in m or "invalid_api_key" in m or "incorrect api key" in m):
        pasos.append("Tu OPENAI_API_KEY no fue aceptada: revisa que esté bien copiada en el .env.")
    if "openai" in m and ("429" in m or "insufficient_quota" in m or "billing" in m):
        pasos.append("Tu cuenta de OpenAI no tiene saldo o cuota para voz: revisa platform.openai.com → Billing.")
    if "403" in m or "invalid response status" in m or "handshake" in m:
        pasos.append("El servicio de voz gratis de Microsoft está rechazando conexiones desde el 10 de octubre "
                     "de 2026 (lo cambió Microsoft, no es tu PC). Por ahora te respondo por texto. Cuando salga "
                     "una versión nueva de edge-tts, escribe  pip install -U edge-tts  y reinicia la app.")
    if "certificate" in m or "sslerror" in m or "ssl handshake" in m or "certverif" in m:
        pasos.append("Algo en tu computadora (antivirus, VPN o proxy) está interfiriendo con la conexión segura.")
    if any(k in m for k in ("cannot connect", "getaddrinfo", "name or service", "timed out", "timeout",
                            "connection refused", "network is unreachable", "no address")):
        pasos.append("No hay conexión con el servicio de voz: revisa tu internet (o que un VPN o el "
                     "antivirus no lo bloqueen).")
    if "no module named" in m:
        pasos.append("Falta una librería: en la terminal escribe  pip install -r requirements.txt")
    if not pasos:
        pasos.append("No pude saber la causa exacta; el detalle de abajo me ayuda a averiguarla.")
    vistos, unicos = set(), []
    for p in pasos:
        if p not in vistos:
            vistos.add(p)
            unicos.append(p)
    return " ".join(unicos)