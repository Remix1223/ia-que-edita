"""
Escucha varias voces para Luna y elige tu favorita.
(Si tienes OPENAI_API_KEY en el .env, también genera muestras con la voz tipo ChatGPT y acento paisa.)

    python probar_voces.py

Crea la carpeta `voces_prueba/` con un audio por voz (y la abre). Escúchalos y, cuando elijas,
pon en tu archivo .env la línea de la voz que más te guste, por ejemplo:
    LUNA_VOZ=es-CO-SalomeNeural
Si la quieres aún más lenta o más grave:
    LUNA_VELOCIDAD=-24%
    LUNA_TONO=-6Hz
"""
import asyncio
import os

import edge_tts

from tools import luna_voz as LV

VOCES = [
    ("es-CO-SalomeNeural", "Colombia · la que usa Luna por defecto"),
    ("es-HN-KarlaNeural", "Honduras"),
    ("es-MX-DaliaNeural", "México · cálida"),
    ("es-US-PalomaNeural", "Latina de EE.UU. · tranquila"),
    ("es-ES-ElviraNeural", "España · serena"),
    ("es-DO-RamonaNeural", "República Dominicana"),
    ("es-AR-ElenaNeural", "Argentina · calmada"),
    ("es-CL-CatalinaNeural", "Chile · suave"),
    ("es-PE-CamilaNeural", "Perú · amable"),
]
TEXTO = ("Hola, soy Luna. Ya mero armamos tu video, Remi. "
         "Dime cómo lo quieres y yo me encargo, ¿listo pues?")
CARPETA = "voces_prueba"


async def _una(voz, ruta):
    com = edge_tts.Communicate(TEXTO, voz, rate=LV.VELOCIDAD, pitch=LV.TONO, volume=LV.VOLUMEN)
    await com.save(ruta)


def main():
    os.makedirs(CARPETA, exist_ok=True)
    fallos = []
    print(f"edge-tts versión: {LV.version_edge_tts()}")
    try:
        import socket
        socket.create_connection(("speech.platform.bing.com", 443), 6).close()
        print("Internet hacia el servicio de voz: OK")
    except Exception as e:  # noqa: BLE001
        print(f"Internet hacia el servicio de voz: FALLA ({e.__class__.__name__}: {e})")
    print(f"Ajuste: velocidad {LV.VELOCIDAD}, tono {LV.TONO}\n")
    ok = 0
    for i, (voz, desc) in enumerate(VOCES, 1):
        ruta = os.path.join(CARPETA, f"{i:02d}_{voz}.mp3")
        try:
            asyncio.run(asyncio.wait_for(_una(voz, ruta), 25))
            print(f"OK     {voz:24} {desc}")
            ok += 1
        except Exception as e:  # noqa: BLE001
            print(f"FALLÓ  {voz:24} {e.__class__.__name__}: {str(e)[:110]}")
            if not fallos:
                fallos.append(str(e))
    if os.getenv("OPENAI_API_KEY"):
        print("\nMuestras con acento paisa (OpenAI):")
        for v in ("marin", "cedar", "coral", "nova", "shimmer", "sage"):
            ruta = os.path.join(CARPETA, f"openai_{v}.mp3")
            try:
                LV.sintetizar_openai(TEXTO, ruta, voz=v)
                print(f"OK     openai_{v}")
                ok += 1
            except Exception as e:  # noqa: BLE001
                print(f"FALLÓ  openai_{v}  {str(e)[:90]}")
        print("Luna usa OpenAI sola mientras tengas la clave. Para elegir voz, en el .env pon, por ejemplo:")
        print("    LUNA_VOZ_OPENAI=marin")
    else:
        print("\n(Para probar el acento paisa real, agrega OPENAI_API_KEY a tu .env y vuelve a correr esto.)")
    if not ok:
        print("\nNo pude generar ninguna.")
        if fallos:
            print("Qué hacer:", LV.explicar_error_voz(fallos[0]))
        return
    print(f"\nListo. Escucha los audios de la carpeta «{CARPETA}» y elige tu favorita.")
    print("Luego pon en tu .env:  LUNA_VOZ=nombre_de_la_voz   (ej. LUNA_VOZ=es-CO-SalomeNeural)")
    try:
        os.startfile(os.path.abspath(CARPETA))       # abre la carpeta en Windows
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    main()