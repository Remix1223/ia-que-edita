"""
GAMEPLAY (etapa 4 del prompt, sección 4): todo por código, reutilizando el análisis que ya existe.

    from tools import gameplay as GP
    j = GP.detectar_juego(mapa)          # {"juego": "minecraft", "nombre": "Minecraft", "genero": "sandbox",
                                         #  "fuente": "análisis del video", "seguro": True}

El juego sale, en orden de confianza, de:
  1. el campo «juego» del análisis de Gemini (la petición que YA se hace al abrir el video: 0 peticiones extra),
  2. el nombre del archivo, 3. el resumen y el título del análisis, 4. lo que dice el jugador (transcripción).
Si nada lo dice, «otro» (y Luna lo dice, no inventa un juego).
"""
import re
import unicodedata
from pathlib import Path

# juego canónico -> (nombre bonito, género, palabras que lo delatan; sin tildes, en minúsculas)
JUEGOS = {
    "minecraft": ("Minecraft", "sandbox", ("minecraft", "creeper", "enderman", "ender dragon", "wither", "aldeano",
                                           "netherite", "nether", "zombie pigman", "redstone", "bedwars", "skywars",
                                           "hypixel", "mine craft")),
    "roblox": ("Roblox", "sandbox", ("roblox", "obby", "robux", "brookhaven", "adopt me", "blox fruits", "doors",
                                     "bloxburg", "piggy", "rainbow friends")),
    "fortnite": ("Fortnite", "shooter", ("fortnite", "victoria royale", "battle bus", "autobus de batalla",
                                         "zero build", "v bucks")),
    "free fire": ("Free Fire", "shooter", ("free fire", "freefire", "garena", "booyah")),
    "valorant": ("Valorant", "shooter", ("valorant",)),
    "call of duty": ("Call of Duty", "shooter", ("call of duty", "warzone", "cod mobile", "codm", "modern warfare")),
    "counter strike": ("Counter-Strike", "shooter", ("counter strike", "cs2", "csgo", "cs go", "defuse")),
    "gta": ("GTA", "mundo_abierto", ("gta", "grand theft auto", "los santos", "gta v", "gta 5", "san andreas")),
    "fnaf": ("FNAF", "terror", ("fnaf", "five nights", "freddy fazbear", "animatronico",
                                "animatronicos", "animatronic", "springtrap")),
    "terror": ("juego de terror", "terror", ("poppy playtime", "huggy", "granny", "resident evil", "outlast",
                                             "amnesia", "phasmophobia", "lethal company", "jumpscare", "juego de terror",
                                             "horror game", "backrooms", "slenderman")),
}
GENEROS = {"sandbox": "juego de construir/explorar", "shooter": "shooter", "mundo_abierto": "mundo abierto",
           "terror": "terror", "otro": "otro"}
# lo que puede decir el análisis de Gemini -> juego canónico
ALIAS = {"free fire": "free fire", "freefire": "free fire", "fortnite": "fortnite", "minecraft": "minecraft",
         "roblox": "roblox", "gta": "gta", "call of duty": "call of duty", "valorant": "valorant",
         "fnaf": "fnaf", "five nights at freddy's": "fnaf", "terror": "terror", "horror": "terror",
         "counter strike": "counter strike", "cs2": "counter strike"}


def _n(t):
    t = "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[_\-.]+", " ", t)


def _buscar(texto):
    """-> (juego, aciertos) del juego con más palabras delatoras en el texto, o (None, 0)."""
    texto = f" {_n(texto)} "
    mejor, n_mejor = None, 0
    for clave, (_nom, _gen, palabras) in JUEGOS.items():
        n = sum(len(re.findall(rf"(?<![a-z]){re.escape(p)}(?![a-z])", texto)) for p in palabras)
        if n > n_mejor:
            mejor, n_mejor = clave, n
    return mejor, n_mejor


def detectar_juego(mapa, nombre_archivo=None):
    """mapa = el de AgenteEditor.h_analizar_video. -> dict con juego, nombre, genero, fuente, seguro."""
    mapa = mapa or {}

    def res(clave, fuente, seguro):
        nom, gen, _ = JUEGOS[clave]
        return {"juego": clave, "nombre": nom, "genero": gen, "fuente": fuente, "seguro": seguro}

    g = _n(mapa.get("juego")).strip()
    if g and g not in ("ninguno", "otro", "none"):
        for alias, clave in ALIAS.items():
            if alias in g:
                return res(clave, "análisis del video", True)
    nombre = nombre_archivo or Path(str(mapa.get("archivo") or "")).stem
    j, n = _buscar(nombre)
    if j:
        return res(j, "nombre del archivo", True)
    j, n = _buscar(" ".join(str(mapa.get(k) or "") for k in ("resumen", "titulo")) + " " +
                   " ".join(str(m.get("que_pasa") or "") for m in mapa.get("momentos") or []))
    if j:
        return res(j, "lo que se ve en el análisis", n >= 2)
    j, n = _buscar(" ".join(f.get("texto", "") for f in mapa.get("frases") or []))
    if j and n >= 2:                                    # una sola palabra suelta en la charla no basta
        return res(j, "lo que dice el jugador", n >= 4)
    es_juego = _n(mapa.get("tipo")) == "gameplay"
    return {"juego": "otro" if es_juego else "ninguno", "nombre": "un juego que no reconocí" if es_juego else "",
            "genero": "otro", "fuente": "nada lo indica", "seguro": False}
