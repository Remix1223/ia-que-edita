"""
Actividad del chat como señal para detectar momentos.

- cargar_youtube(ruta_json)  -> mensajes del chat de un VOD de YouTube (yt-dlp lo baja con el video)
- ChatTwitch(canal)          -> escucha el chat de un directo de Twitch en vivo (anónimo, sin clave)
Los mensajes son tuplas (segundo, texto).
"""
import json
import socket
import threading
import time


def cargar_youtube(ruta_json: str) -> list:
    msgs = []
    try:
        with open(ruta_json, encoding="utf-8") as f:
            for linea in f:
                try:
                    d = json.loads(linea)
                    acc = d["replayChatItemAction"]
                    t = int(acc.get("videoOffsetTimeMsec", 0)) / 1000.0
                    for a in acc["actions"]:
                        r = a.get("addChatItemAction", {}).get("item", {}).get("liveChatTextMessageRenderer")
                        if r:
                            texto = "".join(x.get("text", "") for x in r["message"].get("runs", []))
                            msgs.append((t, texto))
                except Exception:  # noqa: BLE001
                    continue
    except OSError:
        pass
    return msgs


class ChatTwitch:
    """Lee el chat público de Twitch por IRC anónimo. Guarda (tiempo_epoch, texto)."""

    def __init__(self, canal: str):
        self.canal = canal.lower().lstrip("#")
        self.mensajes = []
        self._parar = threading.Event()
        self._hilo = None

    def iniciar(self):
        self._hilo = threading.Thread(target=self._correr, daemon=True)
        self._hilo.start()

    def detener(self):
        self._parar.set()

    def _correr(self):
        while not self._parar.is_set():
            try:
                s = socket.create_connection(("irc.chat.twitch.tv", 6667), 10)
                s.settimeout(30)
                s.sendall(b"NICK justinfan12345\r\nJOIN #" + self.canal.encode() + b"\r\n")
                buf = b""
                while not self._parar.is_set():
                    data = s.recv(4096)
                    if not data:
                        raise ConnectionError("Twitch cerró la conexión")
                    buf += data
                    while b"\r\n" in buf:
                        linea, buf = buf.split(b"\r\n", 1)
                        t = linea.decode("utf-8", "ignore")
                        if t.startswith("PING"):
                            s.sendall(b"PONG :tmi.twitch.tv\r\n")
                        elif "PRIVMSG" in t:
                            self.mensajes.append((time.time(), t.split(" :", 1)[-1]))
            except Exception:  # noqa: BLE001
                time.sleep(3)

    def ritmo(self, ultimos_seg=10) -> float:
        """Mensajes por segundo en los últimos segundos."""
        ahora = time.time()
        n = sum(1 for t, _ in self.mensajes[-2000:] if ahora - t <= ultimos_seg)
        return n / ultimos_seg


# ----------------------------------------------------------------------------------------------
# Chat con la librería chat-downloader:  pip install chat-downloader
# Sirve para YouTube y Twitch, tanto en VIVO como en videos ya grabados (VOD).
# ----------------------------------------------------------------------------------------------

def hay_chat_downloader() -> bool:
    try:
        import chat_downloader  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def cargar_vod(url: str, progreso=None, max_mensajes=400000) -> list:
    """[(segundo_del_video, texto)] del chat de un video ya grabado de YouTube o Twitch. [] si no se puede."""
    try:
        from chat_downloader import ChatDownloader
        chat = ChatDownloader().get_chat(url, message_types=["text_message"])
    except Exception:  # noqa: BLE001
        return []
    msgs = []
    try:
        for i, m in enumerate(chat):
            t = m.get("time_in_seconds")
            if t is not None and float(t) >= 0:
                msgs.append((float(t), str(m.get("message", ""))))
            if progreso and i % 3000 == 0:
                progreso(f"Leyendo el chat… {len(msgs)} mensajes")
            if i >= max_mensajes:
                break
    except Exception:  # noqa: BLE001
        pass
    return msgs


class ChatEnVivo:
    """Escucha el chat de un directo (YouTube o Twitch) y calcula el ritmo de mensajes."""
    motor = "chat-downloader"

    def __init__(self, url: str):
        self.url = url
        self.mensajes = []
        self._parar = threading.Event()
        self._hilo = None

    def iniciar(self):
        self._hilo = threading.Thread(target=self._correr, daemon=True)
        self._hilo.start()

    def detener(self):
        self._parar.set()

    def _correr(self):
        from chat_downloader import ChatDownloader
        while not self._parar.is_set():
            try:
                chat = ChatDownloader().get_chat(self.url, message_types=["text_message"])
                for m in chat:
                    if self._parar.is_set():
                        return
                    self.mensajes.append((time.time(), str(m.get("message", ""))))
                    if len(self.mensajes) > 6000:
                        del self.mensajes[:2000]
            except Exception:  # noqa: BLE001
                pass
            self._parar.wait(5)                      # se cortó: reintenta

    def ritmo(self, ultimos_seg=10) -> float:
        ahora = time.time()
        return sum(1 for t, _ in self.mensajes[-3000:] if ahora - t <= ultimos_seg) / ultimos_seg


# ----------------------------------------------------------------------------------------------
# KICK (en vivo)  ->  pip install websocket-client      (y opcional: pip install curl_cffi)
# Kick manda su chat por Pusher. Hace falta el "chatroom id" del canal; Kick lo protege con
# Cloudflare, así que si falla puedes ponerlo tú en el .env:  KICK_CHATROOM_ID=123456
# ----------------------------------------------------------------------------------------------
PUSHER_URL = ("wss://ws-us2.pusher.com/app/32cbd69e4b950bf97679"
              "?protocol=7&client=js&version=8.4.0-rc2&flash=false")


def texto_de_pusher(crudo: str):
    """Mensaje de chat dentro de un evento de Pusher (o None si no es un mensaje)."""
    try:
        d = json.loads(crudo)
        if str(d.get("event", "")).endswith("ChatMessageEvent"):
            data = d.get("data")
            data = json.loads(data) if isinstance(data, str) else (data or {})
            return str(data.get("content", ""))
    except Exception:  # noqa: BLE001
        pass
    return None


def kick_chatroom_id(slug: str):
    import os
    if os.getenv("KICK_CHATROOM_ID"):
        return os.getenv("KICK_CHATROOM_ID")
    url = f"https://kick.com/api/v2/channels/{slug}"
    cab = {"Accept": "application/json", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0"}
    for intento in ("curl_cffi", "requests"):
        try:
            if intento == "curl_cffi":
                from curl_cffi import requests as rq
                r = rq.get(url, headers=cab, impersonate="chrome", timeout=20)
            else:
                import requests as rq
                r = rq.get(url, headers=cab, timeout=20)
            if r.status_code == 200:
                return str(r.json()["chatroom"]["id"])
        except Exception:  # noqa: BLE001
            continue
    return None


class _Ritmo:
    """Base común: guarda (hora, texto) y calcula mensajes por segundo."""
    motor = ""
    estado = "iniciando"          # texto para mostrar en la app: qué pasa con el chat

    def _base_init(self):
        self.mensajes = []
        self._parar = threading.Event()
        self._hilo = None

    def iniciar(self):
        self._hilo = threading.Thread(target=self._correr, daemon=True)
        self._hilo.start()

    def detener(self):
        self._parar.set()

    def _meter(self, texto, peso=1):
        ahora = time.time()
        for _ in range(max(1, int(peso))):
            self.mensajes.append((ahora, texto))
        if len(self.mensajes) > 8000:
            del self.mensajes[:3000]

    def ritmo(self, ultimos_seg=10) -> float:
        ahora = time.time()
        return sum(1 for t, _ in self.mensajes[-4000:] if ahora - t <= ultimos_seg) / ultimos_seg


class ChatKick(_Ritmo):
    motor = "Kick (Pusher)"

    def __init__(self, slug: str):
        self.slug = slug.lower().strip("/ ")
        self._base_init()

    def _correr(self):
        try:
            import websocket
        except Exception:  # noqa: BLE001
            self.estado = "falta 'pip install websocket-client'"
            return
        sala = kick_chatroom_id(self.slug)
        if not sala:
            self.estado = "Kick no me dio el id del chat (pon KICK_CHATROOM_ID en el .env)"
            return
        while not self._parar.is_set():
            try:
                ws = websocket.create_connection(PUSHER_URL, timeout=40)
                ws.send(json.dumps({"event": "pusher:subscribe",
                                    "data": {"auth": "", "channel": f"chatrooms.{sala}.v2"}}))
                self.estado = "leyendo el chat de Kick"
                while not self._parar.is_set():
                    crudo = ws.recv()
                    if '"pusher:ping"' in crudo:
                        ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
                        continue
                    t = texto_de_pusher(crudo)
                    if t is not None:
                        self._meter(t)
            except Exception:  # noqa: BLE001
                self.estado = "reconectando al chat de Kick…"
            self._parar.wait(4)


# ----------------------------------------------------------------------------------------------
# TIKTOK (solo directos)  ->  pip install TikTokLive
# Cuenta comentarios, y también regalos y "me gusta" (con menos peso): son señales de hype.
# ----------------------------------------------------------------------------------------------
class ChatTikTok(_Ritmo):
    motor = "TikTok Live"

    def __init__(self, usuario: str):
        self.usuario = "@" + usuario.lstrip("@/ ")
        self._base_init()

    def _correr(self):
        try:
            import asyncio
            from TikTokLive import TikTokLiveClient
            from TikTokLive.events import CommentEvent, GiftEvent
        except Exception:  # noqa: BLE001
            self.estado = "falta 'pip install TikTokLive'"
            return
        while not self._parar.is_set():
            try:
                cli = TikTokLiveClient(unique_id=self.usuario)

                @cli.on(CommentEvent)
                async def _c(ev):
                    self._meter(str(getattr(ev, "comment", "")))

                @cli.on(GiftEvent)
                async def _g(ev):
                    self._meter("🎁", 2)

                self.estado = "leyendo el chat de TikTok"
                asyncio.run(cli.connect())
            except Exception:  # noqa: BLE001
                self.estado = "reconectando al chat de TikTok…"
            self._parar.wait(6)


def abrir_chat_vivo(url: str):
    """El mejor lector de chat disponible para ese directo (o None si esa plataforma no tiene)."""
    u = url.lower()
    if "kick.com/" in u:
        return ChatKick(u.split("kick.com/")[1].split("/")[0].split("?")[0])
    if "tiktok.com/" in u and "@" in u:
        return ChatTikTok(u.split("@")[1].split("/")[0].split("?")[0])
    if hay_chat_downloader() and ("youtu" in u or "twitch.tv" in u):
        return ChatEnVivo(url)
    if "twitch.tv/" in u:
        return ChatTwitch(u.split("twitch.tv/")[1].split("/")[0].split("?")[0])
    return None
