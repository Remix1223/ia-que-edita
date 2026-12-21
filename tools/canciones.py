"""
Canciones CONOCIDAS que pegan con tu video (la IA las elige según lo que pasa en él).

    from tools import canciones
    lista = canciones.sugerir(analisis, llm_json, con_letra=True)
    # [{"titulo": "Eye of the Tiger", "artista": "Survivor", "por_que": "...", "local": ruta|None, "youtube": url}]

Luna NO descarga canciones con derechos de autor: te dice cuáles combinan, te deja escucharlas en YouTube y,
si ya la tienes (en tu carpeta musica/ o la mandas con 📎), la usa.
"""
import json

from tools import musica as MU

PROMPT = """Eres un editor experto en edits virales (AMV, TikTok, Reels). Según el video, sugiere canciones REALES y
CONOCIDAS que combinarían muy bien de fondo: por la energía, la historia y los momentos (por ejemplo, para una pelea
épica de boxeo en anime: «Eye of the Tiger» de Survivor, «Till I Collapse» de Eminem, «Hora Cero» de Myke Towers).
Mezcla estilos (rap, rock, reguetón/urbano latino, phonk, electrónica, épica) y que haya en español y en inglés.
{letra}
Responde SOLO JSON: {{"canciones": [{{"titulo": "...", "artista": "...", "genero": "...",
 "por_que": "frase corta de por qué pega con ESTE video y en qué momento"}}]}} con 7 canciones."""

# Por si no hay IA: clásicos que suelen pegar según el ambiente
RESPALDO = {
    "epico": [("Eye of the Tiger", "Survivor"), ("Till I Collapse", "Eminem"), ("Hora Cero", "Myke Towers"),
              ("Lose Yourself", "Eminem"), ("Believer", "Imagine Dragons"), ("Remember the Name", "Fort Minor"),
              ("Can't Hold Us", "Macklemore & Ryan Lewis")],
    "accion": [("Till I Collapse", "Eminem"), ("Enemy", "Imagine Dragons"), ("Hora Cero", "Myke Towers"),
               ("Murder in My Mind", "Kordhell"), ("Unstoppable", "Sia"), ("Thunderstruck", "AC/DC"),
               ("Rockabye", "Clean Bandit")],
    "triste": [("Lovely", "Billie Eilish & Khalid"), ("Another Love", "Tom Odell"), ("Mientes", "Camila"),
               ("Someone You Loved", "Lewis Capaldi"), ("Ojos Color Sol", "Calle 13"), ("Arcade", "Duncan Laurence"),
               ("Fix You", "Coldplay")],
    "gracioso": [("Gangnam Style", "PSY"), ("Gasolina", "Daddy Yankee"), ("Bad Guy", "Billie Eilish"),
                 ("Thriller", "Michael Jackson"), ("Monster", "Kanye West"), ("Danza Kuduro", "Don Omar"),
                 ("Blinding Lights", "The Weeknd")],
    "calmado": [("Sunflower", "Post Malone & Swae Lee"), ("Coffee", "Beabadoobee"), ("Riptide", "Vance Joy"),
                ("Location", "Khalid"), ("Feliz", "Ozuna"), ("Ocean Eyes", "Billie Eilish"), ("Yellow", "Coldplay")],
    "misterio": [("Gangsta's Paradise", "Coolio"), ("Bury a Friend", "Billie Eilish"), ("Sweet Dreams", "Eurythmics"),
                 ("Sail", "AWOLNATION"), ("Cradles", "Sub Urban"), ("Mount Everest", "Labrinth"),
                 ("Rasputin", "Boney M.")],
}


def _local(titulo, artista):
    """¿Ya la tienes en tu carpeta musica/? (busca por título y, si hace falta, título + artista)"""
    for q in (f"{titulo} {artista}", titulo):
        r = MU.buscar_local(q, 1)
        if r:
            return r[0]["ruta"]
    return None


def sugerir(an, llm_json=None, con_letra=None, n=7):
    an = an or {}
    lista = []
    if llm_json is not None:
        letra = ("Tienen que tener VOZ/LETRA (la letra va a salir en pantalla)." if con_letra else
                 "Pueden ser con voz o instrumentales.")
        datos = {"tipo": an.get("tipo"), "juego": an.get("juego"), "ambiente": an.get("ambiente"),
                 "resumen": an.get("resumen"),
                 "momentos": [m.get("que_pasa") for m in (an.get("momentos") or [])][:8],
                 "musica_sugerida": an.get("musica_sugerida")}
        try:
            r = llm_json(PROMPT.format(letra=letra), json.dumps(datos, ensure_ascii=False), 1500)
            for c in (r or {}).get("canciones") or []:
                if c.get("titulo") and c.get("artista"):
                    lista.append({"titulo": str(c["titulo"])[:60], "artista": str(c["artista"])[:50],
                                  "genero": str(c.get("genero", ""))[:20], "por_que": str(c.get("por_que", ""))[:140]})
        except Exception:  # noqa: BLE001
            lista = []
    if not lista:
        base = RESPALDO.get(an.get("ambiente"), RESPALDO["epico"])
        lista = [{"titulo": t, "artista": a, "genero": "", "por_que": "suele pegar con videos de ambiente "
                  + str(an.get("ambiente") or "épico")} for t, a in base]
    for c in lista[:n]:
        c["local"] = _local(c["titulo"], c["artista"])
        c["youtube"] = MU.url_busqueda_youtube(f"{c['titulo']} {c['artista']}")
    lista = lista[:n]
    lista.sort(key=lambda c: c["local"] is None)            # las que ya tienes, primero
    return lista
