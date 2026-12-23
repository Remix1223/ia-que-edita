"""
MEMORIA: la PC del usuario tiene 8 GB y se quedaba sin memoria a mitad de un edit. Aquí:

    from tools import memoria as MEM
    with MEM.paso("render", necesita_mb=900):   # espera su turno, mira la memoria libre y libera al terminar
        ...                                      # (si hay muy poca, lanza PocaMemoria con un aviso claro)

- Whisper, Remotion y el render NUNCA corren a la vez: un solo candado para los pasos pesados (si un paso
  pesado llama a otro dentro, como el render que dibuja los gráficos con Remotion, sigue en el mismo turno).
- Antes de cada paso pesado se mira la memoria libre; si no alcanza, se avisa qué cerrar en vez de fallar a medias.
- Entre pasos se libera memoria (recolector de Python + se devuelve al sistema la que ya no se usa).
Sin dependencias: usa la API de Windows con ctypes (en otro sistema, las funciones devuelven None y no frenan nada).
"""
import ctypes
import gc
import os
import subprocess
import threading
import time
from contextlib import contextmanager

_CANDADO = threading.RLock()
_WIN = os.name == "nt"
_registro = []                    # [(paso, segundos, libre_antes, libre_min)] para medir pruebas


class PocaMemoria(RuntimeError):
    pass


if _WIN:
    import ctypes.wintypes as wt

    class _Estado(ctypes.Structure):
        _fields_ = [("largo", wt.DWORD), ("carga", wt.DWORD), ("total", ctypes.c_ulonglong),
                    ("libre", ctypes.c_ulonglong), ("pag_total", ctypes.c_ulonglong), ("pag_libre", ctypes.c_ulonglong),
                    ("virt_total", ctypes.c_ulonglong), ("virt_libre", ctypes.c_ulonglong), ("ext", ctypes.c_ulonglong)]

    class _Contadores(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("fallos", wt.DWORD), ("pico", ctypes.c_size_t), ("actual", ctypes.c_size_t),
                    ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("archivo", ctypes.c_size_t), ("pico_archivo", ctypes.c_size_t)]

    _k32 = ctypes.WinDLL("kernel32")
    _psapi = ctypes.WinDLL("psapi")
    _k32.GetCurrentProcess.restype = wt.HANDLE
    _psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(_Contadores), wt.DWORD]
    _psapi.EmptyWorkingSet.argtypes = [wt.HANDLE]


def _estado():
    if not _WIN:
        return None
    e = _Estado()
    e.largo = ctypes.sizeof(_Estado)
    if not _k32.GlobalMemoryStatusEx(ctypes.byref(e)):
        return None
    return e


def libre_mb():
    """Memoria física disponible (MB), o None si no se puede saber."""
    e = _estado()
    return int(e.libre // 2**20) if e else None


def total_mb():
    e = _estado()
    return int(e.total // 2**20) if e else None


def proceso_mb():
    """(actual, pico) de memoria de ESTE proceso en MB."""
    if not _WIN:
        return None, None
    c = _Contadores()
    c.cb = ctypes.sizeof(_Contadores)
    if not _psapi.GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None, None
    return int(c.actual // 2**20), int(c.pico // 2**20)


def liberar():
    """Recolector de Python y devolver al sistema las páginas que ya no se usan."""
    gc.collect()
    if _WIN:
        try:
            _psapi.EmptyWorkingSet(_k32.GetCurrentProcess())
        except Exception:  # noqa: BLE001
            pass


# programas que suelen comerse la memoria y el nombre con que el usuario los conoce
_CONOCIDOS = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "opera.exe": "Opera",
              "brave.exe": "Brave", "whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp",
              "discord.exe": "Discord", "spotify.exe": "Spotify", "steam.exe": "Steam", "steamwebhelper.exe": "Steam",
              "teams.exe": "Teams", "ms-teams.exe": "Teams", "code.exe": "VS Code", "obs64.exe": "OBS",
              "robloxplayerbeta.exe": "Roblox", "robloxstudiobeta.exe": "Roblox Studio", "epicgameslauncher.exe": "Epic",
              "telegram.exe": "Telegram", "zoom.exe": "Zoom", "capcut.exe": "CapCut", "photoshop.exe": "Photoshop"}


def comilones(n=3):
    """Los programas abiertos que más memoria usan (de los conocidos): [("Chrome", 1450), ...]."""
    if not _WIN:
        return []
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # noqa: BLE001
        return []
    suma = {}
    for linea in r.stdout.splitlines():
        partes = [x.strip('"') for x in linea.split('","')]
        if len(partes) < 5:
            continue
        nombre = _CONOCIDOS.get(partes[0].lower())
        if not nombre:
            continue
        kb = int("".join(ch for ch in partes[4] if ch.isdigit()) or 0)
        suma[nombre] = suma.get(nombre, 0) + kb // 1024
    return sorted(suma.items(), key=lambda x: -x[1])[:n]


def aviso(necesita_mb, que):
    """Texto para el usuario si no alcanza la memoria, o None si alcanza."""
    libre = libre_mb()
    if libre is None or libre >= necesita_mb:
        return None
    liberar()
    time.sleep(0.3)
    libre = libre_mb() or 0
    if libre >= necesita_mb:
        return None
    abiertos = comilones()
    if abiertos:
        cerrar = ", ".join(f"{n} (~{mb / 1024:.1f} GB)" if mb >= 1024 else f"{n} (~{mb} MB)" for n, mb in abiertos)
        consejo = f"cierra {cerrar}"
    else:
        consejo = "cierra Chrome, WhatsApp u otros programas abiertos"
    return (f"tu PC tiene solo {libre} MB de memoria libre y {que} necesita unos {necesita_mb} MB: {consejo} "
            f"y vuelve a pedírmelo (así no se queda trabado a la mitad)")


@contextmanager
def paso(nombre, necesita_mb=0, que=None):
    """Un paso pesado (whisper / remotion / render): espera su turno (nunca dos a la vez), comprueba la memoria
    libre antes de empezar y libera al terminar."""
    with _CANDADO:
        if necesita_mb:
            msg = aviso(necesita_mb, que or nombre)
            if msg:
                raise PocaMemoria(msg)
        antes = libre_mb()
        minimo = [antes]
        vivo = [True]

        def vigilar():                      # la memoria libre más baja durante el paso (para medir)
            while vivo[0]:
                x = libre_mb()
                if x is not None and (minimo[0] is None or x < minimo[0]):
                    minimo[0] = x
                time.sleep(0.5)
        hilo = threading.Thread(target=vigilar, daemon=True)
        hilo.start()
        t = time.time()
        try:
            yield
        finally:
            vivo[0] = False
            hilo.join(1.0)
            _registro.append((nombre, round(time.time() - t, 1), antes, minimo[0]))
            liberar()


def registro():
    """[(paso, segundos, libre_al_empezar_mb, libre_minima_mb)] de los pasos pesados de este proceso."""
    return list(_registro)
