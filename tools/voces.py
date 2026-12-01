"""
Voces en español (gratis, vía edge-tts) con opción de hombre o mujer.

Para ver TODAS las voces en español que tiene tu PC disponibles:
    python -m tools.voces
"""
import asyncio
import edge_tts

# Códigos de país -> (voz de hombre, voz de mujer)
VOCES = {
    "do": ("es-DO-EmilioNeural", "es-DO-RamonaNeural"),    # República Dominicana
    "mx": ("es-MX-JorgeNeural", "es-MX-DaliaNeural"),      # México
    "us": ("es-US-AlonsoNeural", "es-US-PalomaNeural"),    # Latino de EE.UU.
    "co": ("es-CO-GonzaloNeural", "es-CO-SalomeNeural"),   # Colombia
    "ar": ("es-AR-TomasNeural", "es-AR-ElenaNeural"),      # Argentina
    "es": ("es-ES-AlvaroNeural", "es-ES-ElviraNeural"),    # España
}

PAIS_POR_DEFECTO = "do"
ORDEN_RESPALDO = ["do", "mx", "us", "co", "es"]   # si una voz falla, prueba las siguientes

VELOCIDAD = "+6%"   # un poco más rápido = más energía para reels
TONO = "+0Hz"


def voces_candidatas(genero: str, pais: str = PAIS_POR_DEFECTO) -> list[str]:
    """Lista de voces a intentar, en orden (la primera es la preferida)."""
    idx = 0 if genero == "hombre" else 1
    paises = [pais] + [p for p in ORDEN_RESPALDO if p != pais]
    return [VOCES[p][idx] for p in paises if p in VOCES]


def generar_audio(texto: str, ruta_salida: str, genero: str = "mujer",
                  pais: str = PAIS_POR_DEFECTO) -> tuple[str, str]:
    """
    Genera un mp3 con la voz pedida. Devuelve (ruta, nombre_de_la_voz_usada).
    Si la voz preferida falla, usa la siguiente disponible.
    """
    ultimo_error = None
    for voz in voces_candidatas(genero, pais):
        try:
            async def _sintetizar():
                com = edge_tts.Communicate(texto, voz, rate=VELOCIDAD, pitch=TONO)
                await com.save(ruta_salida)

            asyncio.run(_sintetizar())
            return ruta_salida, voz
        except Exception as e:  # noqa: BLE001
            ultimo_error = e
    raise RuntimeError(f"No se pudo generar la voz ({genero}): {ultimo_error}")


async def _listar():
    voces = await edge_tts.list_voices()
    for v in sorted(voces, key=lambda x: x["ShortName"]):
        if v["Locale"].startswith("es-"):
            print(f'{v["ShortName"]:28} {v["Gender"]}')


if __name__ == "__main__":
    asyncio.run(_listar())