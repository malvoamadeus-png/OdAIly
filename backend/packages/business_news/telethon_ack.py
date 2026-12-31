from __future__ import annotations

import asyncio
import os
import random
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from telethon import TelegramClient, utils

from packages.common.paths import get_paths
from packages.meme_scanner.telegram_helpers import parse_config, resolve_proxy

DEFAULT_ARTICLE_ACK_TEXT = "收到"
DEFAULT_ACK_DELAY_MIN_SECONDS = 2.0
DEFAULT_ACK_DELAY_MAX_SECONDS = 5.0
DEFAULT_ACK_TIMEOUT_SECONDS = 30.0
DEFAULT_TELETHON_SESSION_NAME = "business_news_telethon"


def _parse_non_negative_float(raw: str | None, default: float) -> float:
    text = str(raw or "").strip()
    if not text:
        return default
    try:
        value = float(text)
    except ValueError:
        return default
    return max(0.0, value)


def resolve_business_telethon_credentials() -> tuple[int, str]:
    load_dotenv()
    api_id = (os.getenv("BUSINESS_NEWS_TELETHON_API_ID") or "").strip()
    api_hash = (os.getenv("BUSINESS_NEWS_TELETHON_API_HASH") or "").strip()
    if api_id and api_hash:
        return int(api_id), api_hash
    return parse_config(get_paths().config_dir / "meme_telegram.txt")


def resolve_business_telethon_session_path(explicit: str | None = None) -> str:
    load_dotenv()
    raw = (explicit or os.getenv("BUSINESS_NEWS_TELETHON_SESSION_PATH") or "").strip()
    if raw:
        return str(Path(raw).expanduser())
    return str(get_paths().runtime_dir / DEFAULT_TELETHON_SESSION_NAME)


def resolve_business_telethon_proxy(explicit: str | None = None) -> tuple[Any, ...] | None:
    load_dotenv()
    raw = (
        explicit
        if explicit is not None
        else (os.getenv("BUSINESS_NEWS_TELETHON_PROXY") or "none")
    )
    return resolve_proxy(str(raw or "none").strip())


class BusinessArticleTelethonAcker:
    """Dedicated single-loop Telethon sender for replying '收到' on business articles."""

    def __init__(
        self,
        *,
        session_path: str,
        api_id: int,
        api_hash: str,
        proxy: tuple[Any, ...] | None = None,
        ack_text: str = DEFAULT_ARTICLE_ACK_TEXT,
        delay_min_seconds: float = DEFAULT_ACK_DELAY_MIN_SECONDS,
        delay_max_seconds: float = DEFAULT_ACK_DELAY_MAX_SECONDS,
        timeout_seconds: float = DEFAULT_ACK_TIMEOUT_SECONDS,
    ) -> None:
        self.session_path = str(session_path).strip()
        self.api_id = int(api_id)
        self.api_hash = str(api_hash).strip()
        self.proxy = proxy
        self.ack_text = str(ack_text or DEFAULT_ARTICLE_ACK_TEXT).strip() or DEFAULT_ARTICLE_ACK_TEXT
        self.delay_min_seconds = max(0.0, float(delay_min_seconds))
        self.delay_max_seconds = max(self.delay_min_seconds, float(delay_max_seconds))
        self.timeout_seconds = max(5.0, float(timeout_seconds))

        self.self_user_id: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._client: TelegramClient | None = None
        self._send_lock: asyncio.Lock | None = None
        self._ready = threading.Event()
        self._startup_error: Exception | None = None
        self._closed = False
        self._state_lock = threading.Lock()

    def start(self) -> None:
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._closed = False
            self._startup_error = None
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="business-telethon-ack",
                daemon=True,
            )
            self._thread.start()

        if not self._ready.wait(timeout=max(self.timeout_seconds, 20.0)):
            print("[odaily] business telethon acker startup timed out; will retry on send")
            return
        if self._startup_error is not None:
            print(
                "[odaily] business telethon acker unavailable "
                f"error={type(self._startup_error).__name__}: {self._startup_error}"
            )
        else:
            print(
                "[odaily] business telethon acker ready "
                f"user_id={self.self_user_id or '-'} text={self.ack_text}"
            )

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._send_lock = asyncio.Lock()
        try:
            loop.run_until_complete(self._connect_and_warm())
        except Exception as exc:
            self._startup_error = exc
        finally:
            self._ready.set()
        if self._closed:
            loop.close()
            return
        try:
            loop.run_forever()
        finally:
            if self._client is not None:
                try:
                    loop.run_until_complete(self._client.disconnect())
                except Exception:
                    pass
            loop.close()

    async def _connect_and_warm(self) -> None:
        client = TelegramClient(
            self.session_path,
            self.api_id,
            self.api_hash,
            proxy=self.proxy,
        )
        self._client = client
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError(
                f"Telethon session is not authorized: {self.session_path}"
            )
        me = await client.get_me()
        if me is not None and getattr(me, "id", None) is not None:
            self.self_user_id = str(me.id)
        try:
            await client.get_dialogs()
        except Exception as exc:
            print(
                "[odaily] business telethon dialog warmup failed "
                f"error={type(exc).__name__}"
            )

    def send_ack(self, chat_id: str, *, text: str | None = None) -> int:
        if self._closed:
            raise RuntimeError("Telethon acker is closed")
        if self._thread is None or not self._thread.is_alive():
            self.start()
        loop = self._loop
        if loop is None or loop.is_closed():
            raise RuntimeError("Telethon event loop is unavailable")
        message_text = str(text or self.ack_text).strip() or self.ack_text
        future = asyncio.run_coroutine_threadsafe(
            self._send_in_loop(str(chat_id), message_text),
            loop,
        )
        wait_timeout = self.timeout_seconds + self.delay_max_seconds + 10.0
        return int(future.result(timeout=wait_timeout))

    async def _send_in_loop(self, chat_id: str, text: str) -> int:
        assert self._send_lock is not None
        async with self._send_lock:
            if self._client is None:
                await self._connect_and_warm()
            client = self._client
            assert client is not None
            if not client.is_connected():
                await client.connect()
            if not await client.is_user_authorized():
                raise RuntimeError("Telethon session is not authorized")
            if self.self_user_id is None:
                me = await client.get_me()
                if me is not None and getattr(me, "id", None) is not None:
                    self.self_user_id = str(me.id)

            delay = (
                random.uniform(self.delay_min_seconds, self.delay_max_seconds)
                if self.delay_max_seconds > 0
                else 0.0
            )
            if delay > 0:
                await asyncio.sleep(delay)

            peer_id = int(str(chat_id).strip())
            try:
                entity = await client.get_input_entity(peer_id)
            except ValueError:
                await client.get_dialogs()
                entity = await client.get_input_entity(peer_id)

            sent = await asyncio.wait_for(
                client.send_message(entity, text),
                timeout=self.timeout_seconds,
            )
            return int(sent.id)

    def close(self) -> None:
        with self._state_lock:
            self._closed = True
            loop = self._loop
            thread = self._thread
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)


def build_business_article_telethon_acker() -> BusinessArticleTelethonAcker | None:
    load_dotenv()
    session_path = (os.getenv("BUSINESS_NEWS_TELETHON_SESSION_PATH") or "").strip()
    if not session_path:
        return None
    api_id, api_hash = resolve_business_telethon_credentials()
    proxy = resolve_business_telethon_proxy()
    ack_text = (os.getenv("BUSINESS_NEWS_ARTICLE_ACK_TEXT") or DEFAULT_ARTICLE_ACK_TEXT).strip()
    delay_min = _parse_non_negative_float(
        os.getenv("BUSINESS_NEWS_ARTICLE_ACK_DELAY_MIN_SECONDS"),
        DEFAULT_ACK_DELAY_MIN_SECONDS,
    )
    delay_max = _parse_non_negative_float(
        os.getenv("BUSINESS_NEWS_ARTICLE_ACK_DELAY_MAX_SECONDS"),
        DEFAULT_ACK_DELAY_MAX_SECONDS,
    )
    timeout = _parse_non_negative_float(
        os.getenv("BUSINESS_NEWS_ARTICLE_ACK_TIMEOUT_SECONDS"),
        DEFAULT_ACK_TIMEOUT_SECONDS,
    )
    return BusinessArticleTelethonAcker(
        session_path=str(Path(session_path).expanduser()),
        api_id=api_id,
        api_hash=api_hash,
        proxy=proxy,
        ack_text=ack_text or DEFAULT_ARTICLE_ACK_TEXT,
        delay_min_seconds=delay_min,
        delay_max_seconds=max(delay_min, delay_max),
        timeout_seconds=max(5.0, timeout),
    )


async def login_business_telethon_session(
    *,
    session_path: str | None = None,
    proxy: str | None = None,
) -> int:
    target_session = resolve_business_telethon_session_path(session_path)
    Path(target_session).parent.mkdir(parents=True, exist_ok=True)
    api_id, api_hash = resolve_business_telethon_credentials()
    resolved_proxy = resolve_business_telethon_proxy(proxy)
    client = TelegramClient(target_session, api_id, api_hash, proxy=resolved_proxy)
    await client.start()
    try:
        me = await client.get_me()
        print(
            "[odaily] business telethon login ok "
            f"session={target_session} user_id={getattr(me, 'id', '-')} "
            f"username={getattr(me, 'username', None) or '-'}"
        )
        dialog_peers: dict[int, str] = {}
        async for dialog in client.iter_dialogs():
            dialog_peers[int(utils.get_peer_id(dialog.entity))] = str(dialog.name or "")
        try:
            from .repository import create_business_news_repository

            repo = create_business_news_repository()
            groups = repo.list_dashboard({"page": 0, "page_size": 1}).get("groups") or []
            enabled_groups = [
                g for g in groups if g.get("is_enabled") in (True, 1)
            ]
            if enabled_groups:
                matched = 0
                for group in enabled_groups:
                    cid = int(str(group["chat_id"]).strip())
                    ok = cid in dialog_peers
                    if ok:
                        matched += 1
                    print(
                        f"  group {cid} ({group.get('customer_name') or group.get('chat_title') or '-'}): "
                        f"{'OK' if ok else 'NOT_IN_DIALOGS'}"
                    )
                print(
                    f"[odaily] business telethon enabled groups matched={matched}/{len(enabled_groups)}"
                )
        except Exception as exc:
            print(
                "[odaily] business telethon group check skipped "
                f"error={type(exc).__name__}"
            )
    finally:
        await client.disconnect()
    return 0
