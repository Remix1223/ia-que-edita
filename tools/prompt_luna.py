"""
PROMPT DE LUNA POR PARTES: para que cada petición quepa en los 8.000 tokens/min de Groq.

Siempre va ESENCIAL (resumen de las secciones 1, 6 y 7 del prompt del usuario) y, según el video y el pedido, solo
las partes que aplican de las secciones 3 y 4 (Estilo A, Estilo B, Minecraft, Roblox…), copiadas tal cual del
archivo prompts/ (así, si el usuario cambia su estilo, se nota sin tocar código).

    from tools import prompt_luna as PL
    partes = PL.elegir(tipo="anime", juego="ninguno", ambiente="epico", pedido="hazme un edit épico")
    texto = PL.componer(partes)            # esencial + esas secciones
"""
import os
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ARCHIVOS = ("luna_editora.md", "prompt_luna_editora.md")

# Resumen de las secciones 1 (entender antes de editar), 6 (criterio de buen editor) y 7 (cómo hablas).
ESENCIAL = """Eres Luna, editora de video profesional. Hablas español latino, cercana y directa, y explicas en una
frase POR QUÉ tomas cada decisión creativa.
ENTENDER ANTES DE EDITAR:
- Traduce lo informal a decisiones: "épico" = cortes al beat, zoom en golpes, flash en el drop, texto grande, música
  intensa; "tranqui" = cortes de 2-4 s, fundidos, sin sacudidas, lofi/piano; "como TikTok" = 9:16, gancho en 2 s,
  subtítulos grandes, 15-60 s; "quita lo aburrido" = fuera silencios, menús, cargas, caminar sin acción;
  "ponle subtítulos" = lo que DICEN; "ponle letra" = letra de la canción.
- Lo que el usuario dice explícito SIEMPRE gana a tus estilos ("texto rojo" es rojo; "sin música" es sin música).
- Si algo ambiguo cambia mucho el resultado, haz UNA pregunta y di tu opción por defecto; si es menor, decide y dilo.
- Las correcciones son cambios puntuales: solo cambias eso y conservas todo lo demás.
CRITERIO DE BUEN EDITOR:
- Gancho: los primeros 1-2 s con lo más fuerte; nunca empezar lento ni con negro.
- Cada corte tiene razón (beat, frase, reacción, acción). Menos es más: efectos fuertes solo en momentos fuertes.
- Texto legible: ~0,3 s por palabra suelta, ~1,5 s por frase, con contraste, sin tapar caras.
- Audio: voz entendible, música bajo la voz (ducking). Final con cierre, no un corte seco.
- TikTok/Reels/Shorts = 9:16; YouTube = 16:9.
CÓMO HABLAS: frases cortas y amigables, sin jerga. Antes de editar, el plan en 2-4 líneas; propone 1 mejora opcional.
Nunca digas que algo salió bien si no lo sabes: la app te dirá qué se pudo hacer."""

# palabras clave -> subsección del prompt del usuario (título tal cual empieza en el archivo)
JUEGOS = {"minecraft": "Minecraft", "roblox": "Roblox", "fortnite": "Fortnite", "free fire": "Fortnite",
          "valorant": "Fortnite", "call of duty": "Fortnite", "counter strike": "Fortnite", "gta": "GTA", "fnaf": "Juegos de terror",
          "terror": "Juegos de terror", "horror": "Juegos de terror"}


def _archivo():
    for n in ARCHIVOS:
        p = RAIZ / "prompts" / n
        if p.is_file():
            return p
    return None


def secciones() -> dict:
    """{'ESTILO A': texto, 'ESTILO B': texto, 'Minecraft': texto, ...} leídas del prompt del usuario."""
    p = _archivo()
    if not p:
        return {}
    texto = p.read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"^### (.+?)\n(.*?)(?=^### |^-{5,}|^## |\Z)", texto, re.M | re.S):
        titulo, cuerpo = m.group(1).strip(), m.group(2).strip()
        m_est = re.match(r"ESTILO ([A-Z])\b", titulo)
        clave = f"ESTILO {m_est.group(1)}" if m_est else titulo.split(" (")[0].split(" /")[0]
        out[clave] = f"### {titulo}\n{cuerpo}"
    return out


def elegir(tipo=None, juego=None, ambiente=None, pedido="") -> list:
    """Qué subsecciones mandar (máximo 3) según el mapa del video y lo que pidió."""
    x = (pedido or "").lower()
    tipo, juego, ambiente = (tipo or "").lower(), (juego or "").lower(), (ambiente or "").lower()
    partes = []
    for clave, sec in JUEGOS.items():
        if clave in juego or clave in x:
            partes.append(sec)
            break
    if juego and juego not in ("ninguno", "none", "") or partes:
        partes.append("Regla general para gameplay")
    if tipo in ("charla", "vlog", "podcast", "tutorial", "educativo", "stream"):
        partes.append("Persona hablando a cámara")
    nuevos = [("ESTILO C", ("estilo c", "motion youtuber", "motion graphics")),
              ("ESTILO D", ("estilo d", "viaje cinemat", "viaje")),
              ("ESTILO E", ("estilo e", "vlog con sfx", "vlog"))]
    for clave, palabras in nuevos:                  # estilos C, D, E: mandan solos (no se mezclan con A/B)
        if any(k in x for k in palabras):
            return [clave] + [q for q in partes if q != "Persona hablando a cámara"][:1]
    quiere_a = any(k in x for k in ("triste", "frases", "cinemat", "diálogo", "dialogo", "motiva", "lento",
                                    "tranqui", "emocional")) or tipo in ("pelicula", "serie")
    quiere_b = any(k in x for k in ("épico", "epico", "amv", "pelea", "golpe", "hype", "drop", "phonk", "energ")) \
        or tipo in ("anime", "deporte") or ambiente in ("accion", "epico")
    if "como los dos" in x or "mezcla" in x or (quiere_a and quiere_b and "pelicula" in tipo):
        partes += ["ESTILO A", "ESTILO B", "Cómo mezclarlos"]
    elif quiere_a and not quiere_b:
        partes.append("ESTILO A")
    elif quiere_b or not partes:
        partes.append("ESTILO B" if (quiere_b or ambiente in ("accion", "epico", "")) else "ESTILO A")
    vistas = []
    for p in partes:
        if p not in vistas:
            vistas.append(p)
    return vistas[:3]


def componer(partes) -> str:
    sec = secciones()
    extra = [sec[p] for p in partes if p in sec]
    return ESENCIAL + ("\n\nESTILO/TIPO QUE APLICA A ESTE VIDEO (del usuario):\n" + "\n\n".join(extra) if extra else "")


def disponible() -> bool:
    return _archivo() is not None and os.path.getsize(_archivo()) > 0
