"""
Letras animadas con Remotion (motor de animación profesional): rebote, letra por letra, se rompen al salir,
se escriben solas, texto 3D con sombra larga, karaoke y jerarquía (palabra pequeña encima de la grande).

Luna dibuja la capa de letras con FONDO TRANSPARENTE y luego la pone sobre el video, con el personaje delante.

Necesita Node.js (https://nodejs.org, versión LTS). La primera vez instala Remotion solo (~1-2 min, ~150 MB).
Si no hay Node, el AMV sale igual con las letras de siempre.
"""
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

CARPETA = Path(__file__).resolve().parent.parent / "remotion"
FUENTES = Path(__file__).resolve().parent / "fuentes"
WIN = os.name == "nt"

ANIMS = ("rebote", "letras", "romper", "escribir", "3d", "golpe", "deslizar")
# cada tipo de letra se mueve a su manera (como lo haría un editor): cursivas se escriben, neón titila, bloque golpea
ANIM_POR_FUENTE = {
    "neonderthaw": ("barrido", "escribir"), "pacifico": ("barrido", "escribir"), "lobster": ("barrido", "letras"),
    "cormorant": ("barrido", "letras", "golpe"), "playfair": ("barrido", "letras", "golpe"),
    "cinzel": ("barrido", "golpe", "letras"), "dmserif": ("barrido", "rebote", "golpe"), "abril": ("golpe", "3d", "rebote"),
    "tiltneon": ("parpadeo", "parpadeo", "rebote"), "courier": ("escribir", "escribir", "letras"),
}
CURSIVAS_COMBO = ("lobster", "playfair", "cormorant", "pacifico")
BLOQUES_COMBO = ("anton", "oswald", "cinzel", "pathway")


def _npx():
    return shutil.which("npx.cmd" if WIN else "npx") or shutil.which("npx")


def _chrome():
    """Un Chrome ya instalado (para que Remotion no tenga que descargar el suyo)."""
    c = os.getenv("LUNA_CHROME")
    if c and os.path.exists(c):
        return c
    for p in ("/opt/pw-browsers/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell",):
        if os.path.exists(p):
            return p
    return None


def estado():
    """-> (ok, motivo)"""
    if os.getenv("LUNA_REMOTION", "1") == "0":
        return False, "Remotion está apagado (LUNA_REMOTION=0)"
    if not (CARPETA / "package.json").exists():
        return False, "falta la carpeta «remotion» junto a main.py"
    if not _npx() or not (shutil.which("node") or shutil.which("node.exe")):
        return False, "para las letras animadas instala Node.js (nodejs.org, versión LTS) y reinicia Luna"
    return True, ""


def preparar(progreso=None):
    """Instala Remotion la primera vez. -> (ok, motivo)"""
    ok, motivo = estado()
    if not ok:
        return ok, motivo
    if (CARPETA / "node_modules" / "remotion").exists():
        return True, ""
    if progreso:
        progreso("Instalando el motor de animación (solo la primera vez, 1-2 minutos)…")
    npm = shutil.which("npm.cmd" if WIN else "npm") or shutil.which("npm")
    r = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=CARPETA, capture_output=True, text=True,
                       timeout=900, shell=False)
    if r.returncode != 0:
        return False, "no pude instalar Remotion: " + (r.stderr or r.stdout)[-200:]
    return True, ""


def _fuentes(estilos):
    """Copia las fuentes que se usan a remotion/public/fuentes. -> [{"nombre","archivo"}]"""
    from tools import tipografias as F
    destino = CARPETA / "public" / "fuentes"
    destino.mkdir(parents=True, exist_ok=True)
    lista, vistas = [], set()
    for e in estilos:
        clave = e[2]
        if clave in vistas:
            continue
        vistas.add(clave)
        ruta = F._ruta(clave)
        if ruta and os.path.exists(ruta):
            if not (destino / Path(ruta).name).exists():
                shutil.copy(ruta, destino / Path(ruta).name)
            lista.append({"nombre": f"luna_{clave}", "archivo": Path(ruta).name})
    return lista


def _hex(c):
    return "#%02x%02x%02x" % tuple(int(v) for v in c[:3])


def eventos_a_props(eventos, estilos, W, H, n_frames, fps=30, semilla=1, lineas=None, y_base=None, escala=1.0,
                    posiciones=None):
    """Convierte las palabras del AMV [(t0, t1, w, estilo)] en las de Remotion, con animaciones variadas."""
    from tools import tipografias as F
    from tools.modo_amv import CONECTORES
    rnd = random.Random(semilla)
    fuentes = _fuentes(estilos)
    nombres = {f["nombre"] for f in fuentes}
    out, previa, anim_prev = [], None, None
    for i, (t0, t1, w, e) in enumerate(eventos):
        color, brillo, clave, mayus, borde = estilos[e][:5]
        hueco = len(estilos[e]) > 5 and estilos[e][5]
        anim = rnd.choice([a for a in ANIM_POR_FUENTE.get(clave, ANIMS) if a != anim_prev] or ANIMS)
        anim_prev = anim
        p = {"t0": round(t0, 3), "t1": round(t1, 3), "w": w.upper() if mayus else w,
             "fuente": f"luna_{clave}" if f"luna_{clave}" in nombres else "Impact",
             "color": _hex(color), "brillo": _hex(brillo), "hueco": bool(hueco), "borde": bool(borde),
             "peso": int(F.CATALOGO.get(clave, (0, 0, 0, None))[3] or 400),
             "fuerza": float(estilos[e][6]) if len(estilos[e]) > 6 else 1.0, "anim": anim, "y": round((y_base or 0.5) + 0.07 * ((i * 37) % 7 - 3) / 3, 3)}
        pos = (posiciones or {}).get(i)
        if pos:                                             # palabra chica en una esquina (partes de cine)
            p.update(pos={"x": pos["x"], "y": pos["y"], "ancla": pos["ancla"]},
                     anim="letras")
            out.append(p)
            previa = w
            continue
        limpio = re.sub(r"[^a-z0-9áéíóúñü]", "", w.lower())
        if limpio in CONECTORES and " " not in w.strip():
            p["chica"] = True                               # «de», «la», «the»: chica y elegante
        elif previa and len(previa) <= 8 and t0 - eventos[i - 1][1] < 0.3 and rnd.random() < 0.5:
            # combinación de DOS fuentes: la palabra anterior chica, con una letra que contraste
            cursiva = clave not in CURSIVAS_COMBO and clave not in ("neonderthaw", "lobster")
            otra = rnd.choice(CURSIVAS_COMBO if cursiva else BLOQUES_COMBO)
            if f"luna_{otra}" in nombres:
                p.update(pequena=previa if cursiva else previa.upper(), pequenaFuente=f"luna_{otra}",
                         pequenaPeso=int(F.CATALOGO.get(otra, (0, 0, 0, None))[3] or 400),
                         pequenaColor="#ffffff" if color[0] + color[1] + color[2] < 600 or rnd.random() < 0.5 else _hex(brillo),
                         pequenaModo="cruzada" if cursiva and rnd.random() < 0.6 else "arriba")
        if lineas and i in lineas and rnd.random() < 0.25:  # karaoke de vez en cuando (frase completa)
            linea, k = lineas[i]
            p.update(anim="karaoke", linea=linea, activa=k, y=0.78)
        out.append(p)
        previa = w
    return {"width": W, "height": H, "fps": fps, "frames": int(n_frames), "fuentes": fuentes, "palabras": out,
            "escala": escala}


def _huella():
    """Huella de lo que entra en el paquete de Remotion: el código (src/) y los archivos de public/ (fuentes, iconos)."""
    h = hashlib.md5()
    for base in (CARPETA / "src", CARPETA / "public"):
        for f in sorted(base.rglob("*")):
            if f.is_file():
                st = f.stat()
                h.update(f"{f.relative_to(CARPETA).as_posix()}|{st.st_size}|{int(st.st_mtime)}".encode())
    return h.hexdigest()[:12]


def paquete(progreso=None):
    """Remotion empaqueta todo el proyecto (webpack) en cada render: ~100 s en esta PC. Se empaqueta UNA vez y se
    reutiliza mientras no cambien src/ ni public/. -> ruta del paquete, o «src/index.ts» si no se pudo."""
    base = Path(tempfile.gettempdir()) / "luna_remotion"
    huella = _huella()
    destino = base / f"paquete_{huella}"
    if (destino / "index.html").is_file():
        return str(destino)
    if progreso:
        progreso("Preparando Remotion (solo la primera vez)…")
    for viejo in base.glob("paquete_*"):              # los paquetes viejos son míos (caché temporal de Luna)
        shutil.rmtree(viejo, ignore_errors=True)
    tmp = base / f"paquete_{huella}_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        r = subprocess.run([_npx(), "remotion", "bundle", "src/index.ts", f"--out-dir={tmp}", "--log=error"],
                           cwd=CARPETA, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return "src/index.ts"
    if r.returncode != 0 or not (tmp / "index.html").is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        return "src/index.ts"
    tmp.rename(destino)
    return str(destino)


REMOTION_BASE_MB = 450       # node + el paquete
REMOTION_PESTANA_MB = 300    # cada pestaña de Chrome que dibuja cuadros (--concurrency)


def concurrencia():
    """Cuántas pestañas de Chrome a la vez: según los núcleos Y la memoria libre (con 8 GB y poca libre, una)."""
    from tools import memoria
    nucleos = max(1, (os.cpu_count() or 2) - 1)
    libre = memoria.libre_mb()
    if libre is None:
        return min(4, nucleos)
    return max(1, min(4, nucleos, (libre - REMOTION_BASE_MB) // REMOTION_PESTANA_MB))


def correr(cmd, timeout):
    """Corre Remotion en su turno (nunca a la vez que Whisper o el render) y avisa si no alcanza la memoria."""
    from tools import memoria
    with memoria.paso("remotion", REMOTION_BASE_MB + REMOTION_PESTANA_MB, "animar con Remotion"):
        return subprocess.run(cmd, cwd=CARPETA, capture_output=True, text=True, timeout=timeout)


def carpeta_nueva():
    """Carpeta donde Remotion deja un PNG por cuadro (element-000.png, element-001.png…)."""
    return Path(tempfile.gettempdir()) / "luna_remotion" / f"letras_{os.getpid()}_{random.randint(0, 99999)}"


def capa(eventos, estilos, W, H, n_frames, fps=30, semilla=1, progreso=None, lineas=None, y_base=None, escala=1.0,
         posiciones=None, carpeta=None):
    """Renderiza la capa de letras: una carpeta con un PNG transparente por cuadro. -> (carpeta | None, motivo)"""
    ok, motivo = preparar(progreso)
    if not ok:
        return None, motivo
    props = eventos_a_props(eventos, estilos, W, H, n_frames, fps, semilla, lineas, y_base, escala, posiciones)
    trabajo = Path(tempfile.gettempdir()) / "luna_remotion"
    trabajo.mkdir(parents=True, exist_ok=True)
    f_props = trabajo / f"props_{os.getpid()}_{random.randint(0, 99999)}.json"
    f_props.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    # PNG por cuadro (y no un video VP9): Remotion termina ~2.5 veces antes y Luna lee los cuadros sin decodificar
    salida = Path(carpeta) if carpeta else carpeta_nueva()
    shutil.rmtree(salida, ignore_errors=True)
    cmd = [_npx(), "remotion", "render", paquete(progreso), "Letras", str(salida), f"--props={f_props}",
           "--sequence", "--image-format=png", "--log=error",
           f"--concurrency={concurrencia()}"]
    chrome = _chrome()
    if chrome:
        cmd.append(f"--browser-executable={chrome}")
    if progreso:
        progreso("Animando las letras con Remotion…")
    try:
        r = correr(cmd, 1800)
    except subprocess.TimeoutExpired:
        return None, "Remotion tardó demasiado"
    if r.returncode != 0 or not salida.exists() or not any(salida.glob("*.png")):
        shutil.rmtree(salida, ignore_errors=True)
        return None, "Remotion falló: " + (r.stderr or r.stdout)[-250:]
    return str(salida), ""
