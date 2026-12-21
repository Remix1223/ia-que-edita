"""
CUOTAS GRATIS: cuántas peticiones lleva cada modelo hoy, cuántas quedan (si la API lo informa) y cuándo se renuevan.

Fuentes (no se inventa ninguna cifra):
- Groq manda en cada respuesta x-ratelimit-limit-requests / remaining-requests / reset-requests (por día) y lo mismo
  para tokens por minuto. Se guardan tal cual.
- Gemini NO manda cabeceras de cuota. Su límite diario solo aparece en el error 429 (quotaValue + retryDelay):
  se aprende ahí. Hasta entonces se muestran las peticiones que hizo esta app hoy y «límite desconocido».
  Su día se reinicia a medianoche, hora del Pacífico.

    from tools import cuotas
    cuotas.disponible("gemini-flash-latest")      # False si la API dijo que se agotó y aún no se renueva
    cuotas.resumen()                               # texto corto para mostrar en la app
"""
import datetime as dt
import json
import re
import threading
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ARCHIVO = RAIZ / "cuotas_ia.json"
_CANDADO = threading.Lock()
NOMBRES = {"gemini-flash-latest": "Gemini Flash", "gemini-flash-lite-latest": "Gemini Flash-Lite",
           "openai/gpt-oss-120b": "Groq gpt-oss-120b", "openai/gpt-oss-20b": "Groq gpt-oss-20b",
           "qwen/qwen3.8-27b": "Groq Qwen 3.8"}


# ----------------------------------------------------------------------------- hora del Pacífico (sin tzdata)
def _domingo(anio, mes, n):
    d = dt.date(anio, mes, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)        # primer domingo
    return d + dt.timedelta(weeks=n - 1)


def _offset_pacifico(utc: dt.datetime) -> int:
    """-7 en horario de verano (2.º domingo de marzo 2:00 → 1.er domingo de noviembre 2:00), -8 el resto."""
    a = utc.year
    inicio = dt.datetime.combine(_domingo(a, 3, 2), dt.time(10), dt.timezone.utc)   # 2:00 PST = 10:00 UTC
    fin = dt.datetime.combine(_domingo(a, 11, 1), dt.time(9), dt.timezone.utc)      # 2:00 PDT = 9:00 UTC
    return -7 if inicio <= utc < fin else -8


def ahora_utc():
    return dt.datetime.now(dt.timezone.utc)


def dia_pacifico(utc=None) -> str:
    utc = utc or ahora_utc()
    return (utc + dt.timedelta(hours=_offset_pacifico(utc))).date().isoformat()


def proxima_medianoche_pacifico(utc=None) -> dt.datetime:
    utc = utc or ahora_utc()
    off = _offset_pacifico(utc)
    local = utc + dt.timedelta(hours=off)
    manana = dt.datetime.combine(local.date() + dt.timedelta(days=1), dt.time(0))
    return (manana - dt.timedelta(hours=off)).replace(tzinfo=dt.timezone.utc)


def hora_local(utc: dt.datetime) -> str:
    """'15:04' o 'mañana 03:00' en la hora de esta PC."""
    loc = utc.astimezone()
    hoy = dt.datetime.now().astimezone().date()
    pref = "" if loc.date() == hoy else ("mañana " if loc.date() == hoy + dt.timedelta(days=1) else
                                         loc.strftime("%d/%m "))
    return pref + loc.strftime("%H:%M")


def _duracion(txt) -> float:
    """'14m24s', '2h3m', '7.5s', '48778s' -> segundos."""
    total, ok = 0.0, False
    for num, unidad in re.findall(r"([\d.]+)\s*(ms|h|m|s)", str(txt or "")):
        ok = True
        total += float(num) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[unidad]
    return total if ok else 0.0


# ----------------------------------------------------------------------------- estado persistente
def _leer():
    try:
        return json.loads(ARCHIVO.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _escribir(d):
    try:
        ARCHIVO.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _modelo(d, modelo):
    m = d.setdefault(modelo, {})
    hoy = dia_pacifico() if not modelo.startswith(("openai/", "qwen/", "meta-llama/")) else \
        ahora_utc().date().isoformat()
    if m.get("dia") != hoy:                                 # día nuevo: el contador propio empieza de cero
        m.update(dia=hoy, usadas=0)
    return m


def registrar_uso(modelo):
    with _CANDADO:
        d = _leer()
        m = _modelo(d, modelo)
        m["usadas"] = m.get("usadas", 0) + 1
        _escribir(d)


def registrar_cabeceras_groq(modelo, cabeceras):
    """Groq informa límite, restantes y cuánto falta para recuperar del día (y por minuto)."""
    try:
        lim = int(cabeceras.get("x-ratelimit-limit-requests"))
        quedan = int(cabeceras.get("x-ratelimit-remaining-requests"))
    except (TypeError, ValueError):
        return
    with _CANDADO:
        d = _leer()
        m = _modelo(d, modelo)
        m.update(limite_dia=lim, quedan=quedan, fuente="cabeceras de Groq",
                 recupera_en_s=_duracion(cabeceras.get("x-ratelimit-reset-requests")),
                 visto=ahora_utc().isoformat(), tpm=cabeceras.get("x-ratelimit-limit-tokens"))
        if quedan > 0:
            m.pop("agotado_hasta", None)
        _escribir(d)


def registrar_agotado(modelo, segundos=None, limite=None, por_dia=True, fuente="error 429 de la API"):
    """La API dijo que no quedan peticiones. segundos = cuánto falta para que se renueve (si lo dijo)."""
    with _CANDADO:
        d = _leer()
        m = _modelo(d, modelo)
        if segundos:
            hasta = ahora_utc() + dt.timedelta(seconds=float(segundos))
        elif por_dia and modelo.startswith("gemini"):
            hasta = proxima_medianoche_pacifico()
        else:
            hasta = ahora_utc() + dt.timedelta(seconds=60)
        m["agotado_hasta"] = hasta.isoformat()
        m["quedan"] = 0
        if limite:
            m["limite_dia"] = int(limite)
            m["fuente"] = fuente
        _escribir(d)


def registrar_429_gemini(modelo, error_json) -> dict:
    """Lee un 429 de Gemini. -> {"por_dia": bool, "espera": s, "limite": n|None}"""
    err = (error_json or {}).get("error", {}) if isinstance(error_json, dict) else {}
    limite, espera, por_dia = None, 0.0, False
    for det in err.get("details") or []:
        for v in det.get("violations") or []:
            if "PerDay" in str(v.get("quotaId", "")):
                por_dia = True
            if v.get("quotaValue"):
                limite = v.get("quotaValue")
        if det.get("retryDelay"):
            espera = _duracion(det["retryDelay"])
    if "per day" in str(err.get("message", "")).lower():
        por_dia = True
    if por_dia:
        registrar_agotado(modelo, espera or None, limite, True)
    return {"por_dia": por_dia, "espera": espera, "limite": limite}


def disponible(modelo) -> bool:
    m = _leer().get(modelo) or {}
    hasta = m.get("agotado_hasta")
    if not hasta:
        return True
    try:
        return ahora_utc() >= dt.datetime.fromisoformat(hasta)
    except ValueError:
        return True


def renovacion(modelo) -> str:
    """Cuándo vuelve a haber peticiones, en hora local."""
    m = _leer().get(modelo) or {}
    if m.get("agotado_hasta"):
        try:
            return hora_local(dt.datetime.fromisoformat(m["agotado_hasta"]))
        except ValueError:
            pass
    if modelo.startswith("gemini"):
        return hora_local(proxima_medianoche_pacifico())
    if m.get("recupera_en_s"):
        visto = dt.datetime.fromisoformat(m["visto"]) if m.get("visto") else ahora_utc()
        return hora_local(visto + dt.timedelta(seconds=m["recupera_en_s"]))
    return "cuando la API lo diga (aún no lo informó)"


def estado(modelo) -> dict:
    m = dict(_leer().get(modelo) or {})
    if m.get("dia") not in (dia_pacifico(), ahora_utc().date().isoformat()):
        m["usadas"] = 0
    m["disponible"] = disponible(modelo)
    return m


def resumen(modelos) -> str:
    """Una línea por modelo: 'Gemini Flash: 0 de 20 (agotado, vuelve 03:00)'."""
    partes = []
    for mod in modelos:
        e = estado(mod)
        nombre = NOMBRES.get(mod, mod)
        if not e["disponible"]:
            partes.append(f"{nombre}: agotado (vuelve {renovacion(mod)})")
        elif e.get("quedan") is not None and e.get("fuente") == "cabeceras de Groq":
            partes.append(f"{nombre}: quedan {e['quedan']} de {e.get('limite_dia', '?')}")
        elif e.get("limite_dia"):
            q = max(0, int(e["limite_dia"]) - int(e.get("usadas", 0)))
            partes.append(f"{nombre}: ~{q} de {e['limite_dia']} (contando las de esta app)")
        else:
            partes.append(f"{nombre}: {e.get('usadas', 0)} usadas hoy (límite no informado por la API)")
    return " · ".join(partes)
