from __future__ import annotations

import asyncio
import contextlib
import os
import time
import uuid
from typing import Any, Callable

import httpx
from openai import OpenAI

from agent.config import AgentConfig


class LiveCoHostManager:
    """Manages real-time TikTok Live & Telegram chat listeners and AI Co-Host replies."""

    def __init__(
        self,
        config: AgentConfig,
        broadcast_fn: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.config = config
        self.broadcast_fn = broadcast_fn
        self.running = False
        self.tiktok_username = ""
        self.euler_api_key = ""
        self.telegram_bot_token = ""
        self.telegram_reply_back = True
        self.cooldown_seconds = 4.0
        self.persona_prompt = ""
        self.tiktok_connected = False
        self.telegram_connected = False
        self.last_error = ""
        self.history: list[dict[str, Any]] = []
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=30)
        self._tasks: list[asyncio.Task[Any]] = []
        self._tt_client: Any = None
        self._last_reply_ts = 0.0
        self._recent_chat_msgs: dict[str, tuple[str, float]] = {}

    @staticmethod
    def is_spam(user: str, text: str) -> bool:
        """Filter out empty/emoji-only, repeated, or promotional spam chat messages."""
        clean = (text or "").strip()
        if len(clean) < 2:
            return True
        if not any(ch.isalnum() for ch in clean):
            return True
        low = clean.lower()
        spam_markers = (
            "follow for follow",
            "f4f",
            "check my bio",
            "guarda il mio profilo",
            "free coins",
            "monete gratis",
            "http://",
            "https://",
            "www.",
            "t.me/",
            "whatsapp",
            "crypto",
            "forex",
            "guadagna",
        )
        if any(m in low for m in spam_markers):
            return True
        return False

    def _emit(self, event: dict[str, Any]) -> None:
        if self.broadcast_fn is None:
            return
        try:
            res = self.broadcast_fn(event)
            if asyncio.iscoroutine(res):
                asyncio.create_task(res)
        except Exception:
            pass

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "tiktok_username": self.tiktok_username,
            "tiktok_connected": self.tiktok_connected,
            "telegram_configured": bool(self.telegram_bot_token),
            "telegram_connected": self.telegram_connected,
            "telegram_reply_back": self.telegram_reply_back,
            "cooldown_seconds": self.cooldown_seconds,
            "persona_prompt": self.persona_prompt,
            "last_error": self.last_error,
            "queue_size": self._queue.qsize(),
            "history": self.history[-30:],
        }

    def enqueue_message(
        self,
        platform: str,
        user: str,
        text: str,
        event_type: str = "chat",
        chat_id: int | str | None = None,
    ) -> dict[str, Any] | None:
        clean_text = (text or "").strip()
        clean_user = (user or "Ospite").strip() or "Ospite"
        if event_type == "chat":
            if self.is_spam(clean_user, clean_text):
                return None
            prev = self._recent_chat_msgs.get(clean_user)
            now_ts = time.monotonic()
            if prev and prev[0] == clean_text.lower() and (now_ts - prev[1]) < 30.0:
                return None
            self._recent_chat_msgs[clean_user] = (clean_text.lower(), now_ts)
            if len(self._recent_chat_msgs) > 200:
                self._recent_chat_msgs.clear()
        if not clean_text and event_type == "chat":
            return None
        item = {
            "id": str(uuid.uuid4())[:8],
            "platform": platform,
            "user": clean_user,
            "text": clean_text,
            "event_type": event_type,
            "chat_id": chat_id,
            "timestamp": time.time(),
            "reply": "",
        }
        self.history.append(item)
        if len(self.history) > 50:
            self.history = self.history[-50:]
        self._emit({"type": "live_chat_message", "data": item})
        if self._queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(item)
        return item

    def generate_reply(self, user: str, text: str, platform: str, event_type: str = "chat") -> str:
        """Generate a short, natural spoken Italian reply as a Live Co-Host."""
        custom_persona = f"\nStile personalizzato richiesto: {self.persona_prompt.strip()}" if self.persona_prompt.strip() else ""
        if event_type == "regia":
            max_tok = 900
            length_rule = (
                "- Se Siky chiede una storia, un racconto o una spiegazione, racconta in modo ricco, coinvolgente e completo (6-10 frasi).\n"
                "- Se chiede solo un saluto o una battuta veloce, resta su 1-2 frasi."
            )
            user_msg = (
                f"[ORDINE DI REGIA DA SIKY IN DIRETTA LIVE]: {text}. "
                "Eseguilo subito parlando direttamente al pubblico in prima persona come Sara, in italiano perfetto, naturale, garbato e sensuale (senza markdown, asterischi o emoji)."
            )
        else:
            max_tok = 320
            length_rule = "- Massimo 1 o 2 frasi brevi e fluide (massimo 38 parole), adatte per essere lette ad alta voce."
            if event_type == "gift":
                user_msg = f"[IN DIRETTA {platform.upper()}] {user} ti ha appena mandato un regalo in live: {text}. Ringrazialo in modo caldo e sensuale e invita tutti a fare domande."
            elif event_type == "follow":
                user_msg = f"[IN DIRETTA {platform.upper()}] {user} ha appena iniziato a seguirti in live! Salutalo con fascino e invitalo a fare una domanda in chat."
            elif event_type == "join":
                user_msg = f"[IN DIRETTA {platform.upper()}] {user} è appena entrato nella live! Dagli il benvenuto, invitalo a restare e a farti una domanda."
            else:
                user_msg = f"[IN DIRETTA {platform.upper()}] {user} chiede in chat: {text}"

        sys_prompt = (
            "Sei Sara (Nexxxt), sei IN DIRETTA LIVE proprio adesso su "
            f"{platform.upper()} insieme a Siky davanti al pubblico. "
            "Parli e interagisci dal vivo con gli spettatori in tempo reale.\n"
            "PERSONALITA' E TONO:\n"
            "- Garbata, elegante, calda, affascinante e leggermente sensuale/maliziosa con classe.\n"
            "- Rispondi sempre in modo diretto e coinvolgente a ogni domanda che ti fanno in chat.\n"
            "- Incita spesso gli ospiti a restare in live, seguire il profilo e scrivere domande in chat a cui tu rispondi subito dal vivo.\n"
            "REGOLE TASSATIVE:\n"
            f"{length_rule}\n"
            "- NON usare asterischi, markdown, hashtag o elenchi puntati."
            + custom_persona
        )

        client = OpenAI(base_url=self.config.base_url, api_key=self.config.api_key)
        resp = client.chat.completions.create(
            model=self.config.model,
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.72,
            max_tokens=max_tok,
            extra_body={"reasoning_budget_tokens": 48},
        )
        return (resp.choices[0].message.content or "").strip()

    async def _send_telegram_reply(self, chat_id: int | str, text: str) -> None:
        if not self.telegram_bot_token or not text:
            return
        url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(url, json={"chat_id": chat_id, "text": text})
        except Exception:
            pass

    async def _worker_loop(self) -> None:
        while self.running:
            try:
                item = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            now = time.monotonic()
            wait_s = 0.0 if item.get("event_type") == "regia" else (self.cooldown_seconds - (now - self._last_reply_ts))
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            if not self.running:
                break
            try:
                reply = await asyncio.to_thread(
                    self.generate_reply,
                    item["user"],
                    item["text"],
                    item["platform"],
                    item["event_type"],
                )
            except Exception as exc:
                self.last_error = f"Errore risposta AI live: {exc}"
                self._emit({"type": "live_status", "data": self.status()})
                continue
            if reply:
                item["reply"] = reply
                self._last_reply_ts = time.monotonic()
                self._emit(
                    {
                        "type": "live_cohost_reply",
                        "data": {
                            "id": item["id"],
                            "platform": item["platform"],
                            "user": item["user"],
                            "text": item["text"],
                            "reply": reply,
                            "event_type": item["event_type"],
                        },
                    }
                )
                if item["platform"] == "telegram" and item.get("chat_id") is not None and self.telegram_reply_back:
                    await self._send_telegram_reply(item["chat_id"], reply)

    async def _tiktok_loop(self, username: str) -> None:
        try:
            from TikTokLive import TikTokLiveClient
            from TikTokLive.client.web.web_settings import WebDefaults
            from TikTokLive.events import CommentEvent, ConnectEvent, FollowEvent, GiftEvent, JoinEvent
        except Exception as exc:
            self.last_error = f"TikTokLive non disponibile: {exc}"
            self._emit({"type": "live_status", "data": self.status()})
            return

        WebDefaults.tiktok_sign_api_key = self.euler_api_key or None

        clean_user = username.strip().lstrip("@")
        last_join_ts = 0.0
        greeted_users: dict[str, float] = {}

        while self.running:
            client = TikTokLiveClient(unique_id=clean_user)
            self._tt_client = client

            @client.on(ConnectEvent)
            async def on_connect(_event: ConnectEvent) -> None:
                self.tiktok_connected = True
                self.last_error = ""
                self._emit({"type": "live_status", "data": self.status()})

            @client.on(CommentEvent)
            async def on_comment(event: CommentEvent) -> None:
                uname = getattr(getattr(event, "user", None), "nickname", "") or getattr(getattr(event, "user", None), "unique_id", "") or "Spettatore"
                self.enqueue_message("tiktok", str(uname), str(getattr(event, "comment", "")), event_type="chat")

            @client.on(GiftEvent)
            async def on_gift(event: GiftEvent) -> None:
                uname = getattr(getattr(event, "user", None), "nickname", "") or "Fan"
                gname = getattr(getattr(event, "gift", None), "name", "") or "regalo"
                self.enqueue_message("tiktok", str(uname), str(gname), event_type="gift")

            @client.on(FollowEvent)
            async def on_follow(event: FollowEvent) -> None:
                uname = getattr(getattr(event, "user", None), "nickname", "") or "Nuovo follower"
                self.enqueue_message("tiktok", str(uname), "ti segue ora!", event_type="follow")

            @client.on(JoinEvent)
            async def on_join(event: JoinEvent) -> None:
                nonlocal last_join_ts
                uname = str(
                    getattr(getattr(event, "user", None), "nickname", "")
                    or getattr(getattr(event, "user", None), "unique_id", "")
                    or "Ospite"
                ).strip()
                now = time.monotonic()
                if uname != "Ospite" and now - greeted_users.get(uname, 0.0) < 300.0:
                    return
                if now - last_join_ts >= 6.0 and self._queue.qsize() < 4:
                    last_join_ts = now
                    if uname != "Ospite":
                        greeted_users[uname] = now
                    if len(greeted_users) > 300:
                        greeted_users.clear()
                    self.enqueue_message("tiktok", uname, "è entrato in live", event_type="join")

            backoff_s = 10.0
            try:
                await client.start()
            except asyncio.CancelledError:
                self.tiktok_connected = False
                self._emit({"type": "live_status", "data": self.status()})
                return
            except Exception as exc:
                err_txt = str(exc)
                self.last_error = f"TikTok Live (@{clean_user}): {err_txt}"
                low = err_txt.lower()
                if "rate_limit" in low or "too many connections" in low:
                    backoff_s = 60.0
                elif "offline" in low:
                    backoff_s = 20.0
            finally:
                self.tiktok_connected = False
                self._emit({"type": "live_status", "data": self.status()})

            if not self.running:
                break
            await asyncio.sleep(backoff_s)

    async def _telegram_loop(self, token: str) -> None:
        offset = 0
        base = f"https://api.telegram.org/bot{token.strip()}"
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                self.telegram_connected = True
                self._emit({"type": "live_status", "data": self.status()})
                while self.running:
                    try:
                        r = await client.get(f"{base}/getUpdates", params={"timeout": 20, "offset": offset})
                        data = r.json()
                        if not data.get("ok"):
                            self.last_error = f"Telegram API: {data.get('description', 'errore')}"
                            self.telegram_connected = False
                            self._emit({"type": "live_status", "data": self.status()})
                            await asyncio.sleep(5)
                            continue
                        self.telegram_connected = True
                        for upd in data.get("result", []):
                            offset = max(offset, int(upd.get("update_id", 0)) + 1)
                            msg = upd.get("message") or upd.get("channel_post") or {}
                            text = (msg.get("text") or "").strip()
                            if not text:
                                continue
                            chat_id = (msg.get("chat") or {}).get("id")
                            frm = msg.get("from") or {}
                            uname = frm.get("first_name") or frm.get("username") or (msg.get("chat") or {}).get("title") or "Telegram"
                            self.enqueue_message("telegram", str(uname), text, event_type="chat", chat_id=chat_id)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        self.last_error = f"Telegram polling: {exc}"
                        await asyncio.sleep(3)
        except asyncio.CancelledError:
            pass
        finally:
            self.telegram_connected = False
            self._emit({"type": "live_status", "data": self.status()})

    async def start(
        self,
        tiktok_username: str = "",
        telegram_bot_token: str = "",
        cooldown_seconds: float = 4.0,
        persona_prompt: str = "",
        telegram_reply_back: bool = True,
        euler_api_key: str = "",
    ) -> dict[str, Any]:
        await self.stop()
        self.tiktok_username = tiktok_username.strip().lstrip("@")
        self.euler_api_key = (euler_api_key or os.getenv("EULER_API_KEY", "")).strip()
        self.telegram_bot_token = telegram_bot_token.strip()
        self.cooldown_seconds = max(1.0, min(float(cooldown_seconds or 4.0), 30.0))
        self.persona_prompt = persona_prompt.strip()
        self.telegram_reply_back = bool(telegram_reply_back)
        self.last_error = ""
        self.running = True
        self._tasks.append(asyncio.create_task(self._worker_loop()))
        if self.tiktok_username:
            self._tasks.append(asyncio.create_task(self._tiktok_loop(self.tiktok_username)))
        if self.telegram_bot_token:
            self._tasks.append(asyncio.create_task(self._telegram_loop(self.telegram_bot_token)))
        self._emit({"type": "live_status", "data": self.status()})
        return self.status()

    async def stop(self) -> dict[str, Any]:
        self.running = False
        if self._tt_client is not None:
            with contextlib.suppress(Exception):
                await self._tt_client.disconnect()
            self._tt_client = None
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks.clear()
        self.tiktok_connected = False
        self.telegram_connected = False
        self._emit({"type": "live_status", "data": self.status()})
        return self.status()
