"""Discord bot implementation for counting a fixed target word."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
import logging
import re
import time

import discord
from discord import app_commands
from discord.ext import commands

from src.config import BotConfig
from src.counter import WordCounter, crossed_milestone
from src.database import FireboardPost, WordCountDatabase
from src.fireboard import (
    build_fireboard_content,
    build_fireboard_embed,
    build_fireboard_view,
    count_fire_reactions,
    extract_preview_urls,
    is_fire_emoji,
    select_video_attachment,
)

logger = logging.getLogger(__name__)

_MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}

_PING_INTERVAL_SECONDS = 3.0
_PING_MAX_MESSAGES = 100
_PING_MAX_SECONDS = 300.0

_REMOVE_MAX_MESSAGES = 500
_REMOVE_MAX_SCANNED = 5000
_REMOVE_BULK_DAYS = 13
_MENTION_RE = re.compile(r"^<@!?(\d+)>$")

_FIREBOARD_DEBOUNCE_SECONDS = 2.0
_FIREBOARD_VIDEO_TIMEOUT = 60.0

# Callback used while scanning a channel: receives the messages scanned, the
# occurrences found so far in that channel and an approximate channel progress
# ratio (0.0-1.0) or ``None`` when it cannot be estimated.
ProgressCallback = Callable[[int, int, float | None], Awaitable[None]]


def _format_progress_bar(current: int, total: int, width: int = 20) -> str:
    """Render a text progress bar such as ``████░░░░`` for the given ratio."""
    if total <= 0:
        return "░" * width
    ratio = min(max(current / total, 0.0), 1.0)
    filled = int(ratio * width)
    return "█" * filled + "░" * (width - filled)


def _estimate_channel_progress(
    upper_id: int,
    current_id: int,
    oldest_id: int | None,
) -> float | None:
    """Approximate channel progress from the snowflake id range.

    Discord does not expose a message count for text channels, so the scanned
    span between the original upper bound and the oldest message is used as a
    proxy. Returns ``None`` when the range cannot be computed.
    """
    if oldest_id is None or upper_id <= oldest_id:
        return None
    ratio = (upper_id - current_id) / (upper_id - oldest_id)
    return min(max(ratio, 0.0), 1.0)


def _build_ping_content(mention: str, message: str) -> str:
    """Build a ping message: the mention plus optional text."""
    message = message.strip()
    return f"{mention} {message}" if message else mention


def _parse_remove_args(args: Sequence[str]) -> tuple[int | None, int]:
    """Parse ``[usuario_id] <cantidad>`` for the remove command."""
    if len(args) == 1:
        return None, _parse_remove_amount(args[0])
    if len(args) == 2:
        return _parse_remove_user(args[0]), _parse_remove_amount(args[1])
    raise ValueError(
        "Uso: `!remove [usuario_id] <cantidad>` (máximo "
        f"{_REMOVE_MAX_MESSAGES} mensajes)."
    )


def _parse_remove_user(raw: str) -> int:
    match = _MENTION_RE.match(raw)
    if match is not None:
        return int(match.group(1))
    if raw.isdigit():
        return int(raw)
    raise ValueError("El usuario debe ser un ID numérico o una mención.")


def _parse_remove_amount(raw: str) -> int:
    if not raw.isdigit():
        raise ValueError("La cantidad debe ser un número entero.")
    amount = int(raw)
    if amount <= 0:
        raise ValueError("La cantidad debe ser mayor que 0.")
    if amount > _REMOVE_MAX_MESSAGES:
        raise ValueError(
            f"La cantidad máxima es {_REMOVE_MAX_MESSAGES} mensajes por comando."
        )
    return amount


def _format_rank_badge(position: int) -> str:
    return _MEDALS.get(position, f"`#{position}`")


@dataclass
class _PingSession:
    """State of the single active mention loop."""

    requester_id: int
    requester_name: str
    target_id: int
    target_name: str
    channel_id: int
    stop_event: asyncio.Event
    task: asyncio.Task[None] | None = None
    sent: int = 0


class WordCounterBot(commands.Bot):
    """Discord bot that tracks occurrences of a configured word per user and guild."""

    def __init__(self, config: BotConfig, db: WordCountDatabase, counter: WordCounter) -> None:
        intents = discord.Intents.default()
        intents.message_content = True

        super().__init__(
            command_prefix=config.command_prefix,
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.config = config
        self.db = db
        self.counter = counter
        self._scanning_guilds: set[int] = set()
        self._scan_stop_events: dict[int, asyncio.Event] = {}
        self._active_ping: _PingSession | None = None
        self._ping_lock = asyncio.Lock()
        self._fireboard_pending: dict[int, asyncio.Task[None]] = {}
        self._fireboard_dirty: set[int] = set()
        self._fireboard_locks: dict[int, asyncio.Lock] = {}
        self._fireboard_shutting_down = False
        self._fireboard_channel_warned = False
        self._register_commands()
        self._command_names = self._collect_command_names()

    def _collect_command_names(self) -> set[str]:
        names: set[str] = set()
        for cmd in self.commands:
            names.add(cmd.name.casefold())
            for alias in cmd.aliases:
                names.add(alias.casefold())
        return names

    def _is_prefix_command_text(self, content: str) -> bool:
        prefix = self.config.command_prefix
        if not content.startswith(prefix):
            return False
        rest = content[len(prefix):].lstrip()
        if not rest:
            return False
        first_token = rest.split(maxsplit=1)[0].casefold()
        return first_token in self._command_names

    def _can_use_ping(self, user_id: int) -> bool:
        return (
            user_id in self.config.owner_ids
            or user_id in self.config.ping_allowed_ids
        )

    async def _stop_active_ping(self) -> _PingSession | None:
        """Stop and await the active mention loop, if any."""
        session = self._active_ping
        if session is None:
            return None

        self._active_ping = None
        session.stop_event.set()
        if session.task is not None:
            session.task.cancel()
            try:
                await session.task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Error al detener el ping activo")
        return session

    async def _ping_loop(
        self,
        channel: discord.abc.Messageable,
        member: discord.Member,
        message: str,
        session: _PingSession,
        interval: float = _PING_INTERVAL_SECONDS,
        max_messages: int = _PING_MAX_MESSAGES,
        max_seconds: float = _PING_MAX_SECONDS,
    ) -> None:
        content = _build_ping_content(member.mention, message)
        started_at = time.monotonic()
        sent = 0
        try:
            while sent < max_messages:
                if session.stop_event.is_set():
                    break
                if time.monotonic() - started_at >= max_seconds:
                    break

                try:
                    await channel.send(
                        content,
                        allowed_mentions=discord.AllowedMentions(users=[member]),
                    )
                except discord.Forbidden:
                    logger.warning(
                        "Sin permisos para enviar ping en el canal %s",
                        session.channel_id,
                    )
                    break
                except discord.NotFound:
                    logger.warning(
                        "Canal no encontrado al enviar ping: %s",
                        session.channel_id,
                    )
                    break
                except discord.HTTPException:
                    logger.exception(
                        "Error al enviar ping en el canal %s",
                        session.channel_id,
                    )
                    break

                sent += 1
                session.sent = sent
                if sent >= max_messages:
                    break

                try:
                    await asyncio.wait_for(
                        session.stop_event.wait(),
                        timeout=interval,
                    )
                    break
                except asyncio.TimeoutError:
                    continue
        finally:
            if self._active_ping is session:
                self._active_ping = None

        if not session.stop_event.is_set():
            try:
                await channel.send(f"⏹️ Ping finalizado: {sent} mensajes enviados.")
            except discord.HTTPException:
                pass

    async def _delete_messages(
        self,
        channel: discord.TextChannel | discord.Thread,
        messages: list[discord.Message],
    ) -> tuple[int, int]:
        """Delete messages in bulk when possible and individually for old ones."""
        cutoff = discord.utils.utcnow() - timedelta(days=_REMOVE_BULK_DAYS)
        bulk: list[discord.Message] = []
        single: list[discord.Message] = []

        for message in messages:
            if (
                message.pinned
                or message.is_system()
                or message.created_at < cutoff
            ):
                single.append(message)
            else:
                bulk.append(message)

        deleted = 0
        failed = 0

        for start in range(0, len(bulk), 100):
            chunk = bulk[start:start + 100]
            if len(chunk) > 1:
                try:
                    await channel.delete_messages(chunk)
                    deleted += len(chunk)
                    continue
                except discord.HTTPException:
                    pass

            for message in chunk:
                try:
                    await message.delete()
                    deleted += 1
                except discord.HTTPException:
                    failed += 1

        for message in single:
            try:
                await message.delete()
                deleted += 1
            except discord.HTTPException:
                failed += 1

        return deleted, failed

    async def close(self) -> None:
        await self._stop_active_ping()
        self._fireboard_shutting_down = True
        pending = list(self._fireboard_pending.values())
        self._fireboard_pending.clear()
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await super().close()

    async def setup_hook(self) -> None:
        try:
            synced = await self.tree.sync()
            logger.info("Comandos slash sincronizados: %d", len(synced))
        except discord.HTTPException as exc:
            logger.warning("No se pudieron sincronizar los comandos slash: %s", exc)

    async def on_ready(self) -> None:
        assert self.user is not None
        logger.info("Bot conectado como %s (ID: %s)", self.user, self.user.id)
        logger.info(
            "Contando la palabra configurada en %d servidor(es).",
            len(self.guilds),
        )
        if self.config.fireboard_channel_id is not None:
            logger.info(
                "Fireboard activo en el canal %s (umbral %d reacciones).",
                self.config.fireboard_channel_id,
                self.config.fireboard_threshold,
            )

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        ctx = await self.get_context(message)
        if ctx.valid:
            await self.invoke(ctx)
            return

        if (
            self.config.allowed_channel_ids
            and message.channel.id not in self.config.allowed_channel_ids
        ):
            return

        occurrences = self.counter.count_occurrences(message.content)
        if occurrences > 0:
            total_count = await asyncio.to_thread(
                self.db.record_live_occurrence,
                message.guild.id,
                message.channel.id,
                message.author.id,
                self.counter.normalized_word,
                occurrences,
                message.id,
            )
            if total_count is not None:
                milestone = crossed_milestone(
                    total_count - occurrences,
                    total_count,
                    self.config.announce_every,
                )
                if milestone is not None:
                    reply = (
                        f"Ya van {total_count} veces!"
                        if total_count == milestone
                        else f"Ya van {total_count} veces! (hito de {milestone})"
                    )
                    try:
                        await message.channel.send(reply)
                    except discord.HTTPException as exc:
                        logger.warning(
                            "No se pudo enviar el aviso de conteo en el canal %s: %s",
                            message.channel.id,
                            exc,
                        )

    # ------------------------------------------------------------------
    # Fireboard
    # ------------------------------------------------------------------
    def _fireboard_enabled(self) -> bool:
        return self.config.fireboard_channel_id is not None

    def _track_fireboard_reaction(
        self, payload: discord.RawReactionActionEvent
    ) -> bool:
        if not self._fireboard_enabled() or payload.guild_id is None:
            return False
        if payload.channel_id == self.config.fireboard_channel_id:
            return False
        return is_fire_emoji(payload.emoji, self.config.fireboard_emoji)

    async def on_raw_reaction_add(
        self, payload: discord.RawReactionActionEvent
    ) -> None:
        if self._track_fireboard_reaction(payload):
            self._schedule_fireboard_sync(
                payload.message_id, payload.channel_id, payload.guild_id
            )

    async def on_raw_reaction_remove(
        self, payload: discord.RawReactionActionEvent
    ) -> None:
        if self._track_fireboard_reaction(payload):
            self._schedule_fireboard_sync(
                payload.message_id, payload.channel_id, payload.guild_id
            )

    async def on_raw_reaction_clear(
        self, payload: discord.RawReactionClearEvent
    ) -> None:
        if not self._fireboard_enabled() or payload.guild_id is None:
            return
        if payload.channel_id == self.config.fireboard_channel_id:
            return
        self._schedule_fireboard_sync(
            payload.message_id, payload.channel_id, payload.guild_id
        )

    async def on_raw_reaction_clear_emoji(
        self, payload: discord.RawReactionClearEmojiEvent
    ) -> None:
        if not self._fireboard_enabled() or payload.guild_id is None:
            return
        if payload.channel_id == self.config.fireboard_channel_id:
            return
        if not is_fire_emoji(payload.emoji, self.config.fireboard_emoji):
            return
        self._schedule_fireboard_sync(
            payload.message_id, payload.channel_id, payload.guild_id
        )

    async def on_raw_message_delete(
        self, payload: discord.RawMessageDeleteEvent
    ) -> None:
        if not self._fireboard_enabled():
            return

        if payload.channel_id == self.config.fireboard_channel_id:
            post = await asyncio.to_thread(
                self.db.get_fireboard_post_by_board_message, payload.message_id
            )
            if post is not None:
                await asyncio.to_thread(
                    self.db.delete_fireboard_post, post.source_message_id
                )
                self._schedule_fireboard_sync(
                    post.source_message_id,
                    post.source_channel_id,
                    post.guild_id,
                )
            return

        await self._remove_fireboard_entry(payload.message_id)

    async def on_raw_bulk_message_delete(
        self, payload: discord.RawBulkMessageDeleteEvent
    ) -> None:
        if not self._fireboard_enabled():
            return

        for message_id in payload.message_ids:
            if payload.channel_id == self.config.fireboard_channel_id:
                post = await asyncio.to_thread(
                    self.db.get_fireboard_post_by_board_message, message_id
                )
                if post is not None:
                    await asyncio.to_thread(
                        self.db.delete_fireboard_post, post.source_message_id
                    )
                    self._schedule_fireboard_sync(
                        post.source_message_id,
                        post.source_channel_id,
                        post.guild_id,
                    )
            else:
                await self._remove_fireboard_entry(message_id)

    def _schedule_fireboard_sync(
        self, message_id: int, channel_id: int, guild_id: int
    ) -> None:
        self._fireboard_dirty.add(message_id)
        if message_id in self._fireboard_pending:
            return

        task = asyncio.create_task(
            self._fireboard_worker(message_id, channel_id, guild_id)
        )
        self._fireboard_pending[message_id] = task

    async def _fireboard_worker(
        self, message_id: int, channel_id: int, guild_id: int
    ) -> None:
        try:
            while True:
                await asyncio.sleep(_FIREBOARD_DEBOUNCE_SECONDS)
                self._fireboard_dirty.discard(message_id)
                try:
                    await self._sync_fireboard(message_id, channel_id, guild_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception(
                        "Error actualizando el fireboard del mensaje %s",
                        message_id,
                    )
                if message_id not in self._fireboard_dirty:
                    break
        finally:
            self._fireboard_pending.pop(message_id, None)
            if (
                message_id in self._fireboard_dirty
                and not self._fireboard_shutting_down
            ):
                self._schedule_fireboard_sync(message_id, channel_id, guild_id)

    async def _sync_fireboard(
        self, message_id: int, channel_id: int, guild_id: int
    ) -> None:
        if not self._fireboard_enabled():
            return

        lock = self._fireboard_locks.setdefault(message_id, asyncio.Lock())
        async with lock:
            try:
                source_channel = self.get_channel(channel_id)
                if source_channel is None:
                    source_channel = await self.fetch_channel(channel_id)
            except discord.HTTPException:
                return

            if not isinstance(source_channel, (discord.TextChannel, discord.Thread)):
                return
            if source_channel.guild.id != guild_id:
                return
            if source_channel.is_nsfw():
                return

            try:
                message = await source_channel.fetch_message(message_id)
            except discord.NotFound:
                await self._remove_fireboard_entry_locked(message_id)
                return
            except discord.Forbidden:
                return
            except discord.HTTPException:
                logger.warning(
                    "No se pudo leer el mensaje %s para el fireboard",
                    message_id,
                )
                return

            if message.author.bot:
                return

            reaction_count = count_fire_reactions(
                message, self.config.fireboard_emoji
            )
            post = await asyncio.to_thread(
                self.db.get_fireboard_post, message_id
            )

            if reaction_count < self.config.fireboard_threshold:
                if post is not None:
                    await self._remove_fireboard_entry_locked(message_id, post)
                return

            if post is not None and post.reaction_count == reaction_count:
                return

            board_channel = await self._get_fireboard_channel()
            if board_channel is None:
                return
            if board_channel.guild.id != guild_id:
                return

            content = build_fireboard_content(
                reaction_count,
                extract_preview_urls(message),
                emoji=self.config.fireboard_emoji,
            )
            view = build_fireboard_view(message.jump_url)

            if post is None:
                await self._publish_fireboard_message(
                    message,
                    message_id,
                    guild_id,
                    channel_id,
                    board_channel,
                    content,
                    view,
                    reaction_count,
                )
                return

            try:
                board_message = board_channel.get_partial_message(
                    post.board_message_id
                )
                # Only the content is edited: replacing the embed list would
                # drop the link preview Discord generated for the URL.
                await board_message.edit(content=content)
            except discord.NotFound:
                await self._publish_fireboard_message(
                    message,
                    message_id,
                    guild_id,
                    channel_id,
                    board_channel,
                    content,
                    view,
                    reaction_count,
                )
                return
            except discord.HTTPException:
                logger.exception(
                    "No se pudo actualizar el fireboard del mensaje %s",
                    message_id,
                )
                return

            await asyncio.to_thread(
                self.db.update_fireboard_count, message_id, reaction_count
            )

    def _fireboard_video_limit(self, guild: discord.Guild | None) -> int:
        cap_mb = self.config.fireboard_max_video_mb
        if cap_mb <= 0:
            return 0
        guild_limit = getattr(guild, "filesize_limit", None)
        if not isinstance(guild_limit, int) or guild_limit <= 0:
            guild_limit = 10 * 1024 * 1024
        return min(cap_mb * 1024 * 1024, guild_limit)

    async def _download_fireboard_video(
        self, attachment: discord.Attachment
    ) -> discord.File | None:
        try:
            return await asyncio.wait_for(
                attachment.to_file(), timeout=_FIREBOARD_VIDEO_TIMEOUT
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Se agotó el tiempo descargando el video %s del fireboard",
                attachment.filename,
            )
        except discord.HTTPException:
            logger.exception(
                "No se pudo descargar el video %s para el fireboard",
                attachment.filename,
            )
        return None

    async def _send_fireboard_post(
        self,
        board_channel: discord.TextChannel,
        content: str,
        embed: discord.Embed,
        view: discord.ui.View,
        file: discord.File | None,
    ) -> discord.Message | None:
        try:
            return await board_channel.send(
                content=content,
                embed=embed,
                view=view,
                file=file,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            logger.exception("No se pudo publicar en el fireboard")
            return None

    async def _publish_fireboard_message(
        self,
        message: discord.Message,
        message_id: int,
        guild_id: int,
        channel_id: int,
        board_channel: discord.TextChannel,
        content: str,
        view: discord.ui.View,
        reaction_count: int,
    ) -> None:
        video = select_video_attachment(
            message, self._fireboard_video_limit(board_channel.guild)
        )
        video_file = None
        if video is not None:
            video_file = await self._download_fireboard_video(video)
            if video_file is None:
                video = None

        embed = build_fireboard_embed(
            message,
            emoji=self.config.fireboard_emoji,
            skip_attachment=video,
        )
        board_message = await self._send_fireboard_post(
            board_channel, content, embed, view, video_file
        )
        if board_message is None and video_file is not None:
            logger.warning(
                "Reintentando publicar el mensaje %s sin el video adjunto",
                message_id,
            )
            embed = build_fireboard_embed(
                message, emoji=self.config.fireboard_emoji
            )
            board_message = await self._send_fireboard_post(
                board_channel, content, embed, view, None
            )
        if board_message is None:
            return

        await asyncio.to_thread(
            self.db.save_fireboard_post,
            message_id,
            guild_id,
            channel_id,
            board_message.id,
            reaction_count,
        )

    async def _get_fireboard_channel(self) -> discord.TextChannel | None:
        channel_id = self.config.fireboard_channel_id
        if channel_id is None:
            return None

        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except discord.HTTPException:
                if not self._fireboard_channel_warned:
                    logger.warning(
                        "No se pudo obtener el canal del fireboard (%s)",
                        channel_id,
                    )
                    self._fireboard_channel_warned = True
                return None

        if not isinstance(channel, discord.TextChannel):
            if not self._fireboard_channel_warned:
                logger.warning(
                    "El canal del fireboard (%s) no es un canal de texto",
                    channel_id,
                )
                self._fireboard_channel_warned = True
            return None
        return channel

    async def _remove_fireboard_entry(
        self, message_id: int, post: FireboardPost | None = None
    ) -> None:
        lock = self._fireboard_locks.setdefault(message_id, asyncio.Lock())
        async with lock:
            await self._remove_fireboard_entry_locked(message_id, post)

    async def _remove_fireboard_entry_locked(
        self, message_id: int, post: FireboardPost | None = None
    ) -> None:
        if post is None:
            post = await asyncio.to_thread(
                self.db.get_fireboard_post, message_id
            )
        if post is None:
            return

        board_channel = await self._get_fireboard_channel()
        if board_channel is not None:
            try:
                partial = board_channel.get_partial_message(post.board_message_id)
                await partial.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException:
                logger.warning(
                    "No se pudo borrar el mensaje del fireboard %s",
                    post.board_message_id,
                )

        await asyncio.to_thread(self.db.delete_fireboard_post, message_id)

    async def _send_total_embed(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        total_count, unique_speakers = await asyncio.gather(
            asyncio.to_thread(
                self.db.get_total_count,
                ctx.guild.id,
                self.counter.normalized_word,
            ),
            asyncio.to_thread(
                self.db.get_unique_speakers_count,
                ctx.guild.id,
                self.counter.normalized_word,
            ),
        )

        veces_label = "vez" if total_count == 1 else "veces"
        personas_label = "persona" if unique_speakers == 1 else "personas"

        embed = discord.Embed(
            title=f"📊 Conteo total — \"{self.counter.raw_word}\"",
            description=(
                f"En **{ctx.guild.name}** se ha dicho **{total_count:,}** {veces_label} "
                f"entre **{unique_speakers:,}** {personas_label}."
            ),
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed)

    async def _resolve_display_name(self, guild: discord.Guild, user_id: int) -> str:
        member = guild.get_member(user_id)
        if member is not None:
            return member.display_name

        user = self.get_user(user_id)
        if user is not None:
            return user.display_name

        try:
            fetched = await self.fetch_user(user_id)
            return fetched.display_name
        except discord.HTTPException:
            return f"Usuario ({user_id})"

    def _register_commands(self) -> None:
        @self.hybrid_command(
            name="top",
            description="Muestra el ranking de personas que más han dicho la palabra.",
        )
        @app_commands.describe(cantidad="Cantidad de usuarios a mostrar en el ranking (1-25)")
        async def top_command(ctx: commands.Context, cantidad: int | None = None) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            limit = self.config.top_limit if cantidad is None else max(1, min(cantidad, 25))
            top_users, total_count = await asyncio.gather(
                asyncio.to_thread(
                    self.db.get_top_users,
                    ctx.guild.id,
                    self.counter.normalized_word,
                    limit,
                ),
                asyncio.to_thread(
                    self.db.get_total_count,
                    ctx.guild.id,
                    self.counter.normalized_word,
                ),
            )

            if not top_users:
                await ctx.send(
                    f"Todavía nadie ha dicho **{self.counter.raw_word}** en este servidor."
                )
                return

            names = await asyncio.gather(
                *(self._resolve_display_name(ctx.guild, user_id) for user_id, _ in top_users)
            )

            lines: list[str] = []
            for idx, ((user_id, count), display_name) in enumerate(zip(top_users, names), start=1):
                badge = _format_rank_badge(idx)
                veces_label = "vez" if count == 1 else "veces"
                lines.append(
                    f"{badge} **{discord.utils.escape_markdown(display_name)}** (<@{user_id}>) — **{count:,}** {veces_label}"
                )

            embed = discord.Embed(
                title=f"🏆 Top {len(top_users)} — \"{self.counter.raw_word}\"",
                description="\n".join(lines),
                color=discord.Color.gold(),
            )
            embed.set_footer(
                text=f"Total en {ctx.guild.name}: {total_count:,} veces"
            )
            await ctx.send(embed=embed)

        @self.hybrid_command(
            name="total",
            description="Muestra cuántas veces se ha dicho la palabra en total en el servidor.",
        )
        async def total_command(ctx: commands.Context) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            await self._send_total_embed(ctx)

        @self.hybrid_command(
            name="conteo",
            description="Muestra el conteo general del servidor, o el de un usuario específico.",
        )
        @app_commands.describe(usuario="Usuario a consultar (opcional; si se omite muestra el total general)")
        async def count_command(
            ctx: commands.Context,
            usuario: discord.Member | discord.User | None = None,
        ) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            if usuario is None:
                await self._send_total_embed(ctx)
                return

            user_count, total_count = await asyncio.gather(
                asyncio.to_thread(
                    self.db.get_user_count,
                    ctx.guild.id,
                    usuario.id,
                    self.counter.normalized_word,
                ),
                asyncio.to_thread(
                    self.db.get_total_count,
                    ctx.guild.id,
                    self.counter.normalized_word,
                ),
            )

            veces_label = "vez" if user_count == 1 else "veces"
            share_pct = (user_count / total_count * 100) if total_count > 0 else 0.0

            embed = discord.Embed(
                title=f"💬 Conteo individual — \"{self.counter.raw_word}\"",
                description=(
                    f"**{discord.utils.escape_markdown(usuario.display_name)}** la ha dicho "
                    f"**{user_count:,}** {veces_label}."
                ),
                color=discord.Color.green(),
            )
            if total_count > 0:
                embed.set_footer(
                    text=f"Representa el {share_pct:.1f}% del total del servidor ({total_count:,})."
                )
            await ctx.send(embed=embed)

        @self.hybrid_command(
            name="ayuda",
            aliases=["help"],
            description="Muestra los comandos disponibles del bot contador.",
        )
        async def help_command(ctx: commands.Context) -> None:
            prefix = self.config.command_prefix
            embed = discord.Embed(
                title="📖 Comandos del Bot Contador",
                description=(
                    f"Palabra rastreada: **{self.counter.raw_word}**\n"
                    f"Puedes usar comandos con `/` o con el prefijo `{prefix}`."
                ),
                color=discord.Color.teal(),
            )
            embed.add_field(
                name=f"`/top` o `{prefix}top [cantidad]`",
                value="Muestra el ranking de quienes más dicen la palabra y el total global.",
                inline=False,
            )
            embed.add_field(
                name=f"`/conteo` o `{prefix}conteo [@usuario]`",
                value="Sin usuario muestra el total general del servidor; con usuario muestra su conteo individual.",
                inline=False,
            )
            embed.add_field(
                name=f"`/total` o `{prefix}total`",
                value="Alias rápido para ver el total general del servidor.",
                inline=False,
            )
            if self._can_use_ping(ctx.author.id):
                embed.add_field(
                    name=f"`/ping @usuario [mensaje]` o `{prefix}ping @usuario [mensaje]`",
                    value="Menciona al usuario cada 3 segundos (máximo 5 minutos o 100 mensajes). Sin mensaje, envía solo la mención.",
                    inline=False,
                )
                embed.add_field(
                    name=f"`/pingstop` o `{prefix}pingstop`",
                    value="Detiene el ping activo.",
                    inline=False,
                )
            if ctx.author.id in self.config.owner_ids:
                embed.add_field(
                    name=f"`/escanear` o `{prefix}escanear [#canal]` *(solo dueño)*",
                    value="Escanea el historial de mensajes del servidor o de un canal sin duplicar conteos y muestra el progreso.",
                    inline=False,
                )
                embed.add_field(
                    name=f"`/detener` o `{prefix}detener` *(solo dueño)*",
                    value="Detiene el escaneo de historial en curso sin perder el progreso ya guardado.",
                    inline=False,
                )
                embed.add_field(
                    name=f"`{prefix}remove [usuario_id] <cantidad>` *(solo dueño)*",
                    value="Borra los últimos mensajes del canal. Sin ID borra los de todos; con ID, solo los de ese usuario. Máximo 500 por uso.",
                    inline=False,
                )
            await ctx.send(embed=embed)

        @self.hybrid_command(
            name="escanear",
            description="Escanea el historial de mensajes (exclusivo para el dueño del bot).",
        )
        @app_commands.describe(canal="Canal específico a escanear (opcional; si se omite escanea todos)")
        async def scan_command(
            ctx: commands.Context,
            canal: discord.TextChannel | None = None,
        ) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            if not self.config.owner_ids:
                await ctx.send(
                    "⚠️ No hay `OWNER_IDS` configurado en `.env`. Agrégalo para habilitar este comando.",
                    ephemeral=True,
                )
                return

            if ctx.author.id not in self.config.owner_ids:
                await ctx.send(
                    "❌ Este comando es exclusivo para el dueño del bot.",
                    ephemeral=True,
                )
                return

            if ctx.guild.id in self._scanning_guilds:
                await ctx.send(
                    "⏳ Ya hay un escaneo de historial en curso en este servidor.",
                    ephemeral=True,
                )
                return

            if (
                canal is not None
                and self.config.allowed_channel_ids
                and canal.id not in self.config.allowed_channel_ids
            ):
                await ctx.send(
                    "⚠️ Ese canal no está incluido en `ALLOWED_CHANNEL_IDS`.",
                    ephemeral=True,
                )
                return

            channels = (
                [canal]
                if canal is not None
                else [
                    ch
                    for ch in ctx.guild.text_channels
                    if not self.config.allowed_channel_ids
                    or ch.id in self.config.allowed_channel_ids
                ]
            )

            await ctx.defer()
            stop_event = asyncio.Event()
            self._scan_stop_events[ctx.guild.id] = stop_event
            self._scanning_guilds.add(ctx.guild.id)
            started_at = time.monotonic()

            scanned_channels = 0
            already_scanned = 0
            skipped_permissions = 0
            total_messages = 0
            total_occurrences = 0
            cancelled = False

            total_channels = len(channels)
            completed_channels = 0
            current_channel_index = 0
            current_channel_name = ""
            live_messages = 0
            live_occurrences = 0
            live_channel_percent: float | None = None

            def build_status_text() -> str:
                percentage = (
                    completed_channels / total_channels * 100
                    if total_channels
                    else 100.0
                )
                bar = _format_progress_bar(completed_channels, total_channels)
                lines = [
                    f"🔍 **Escaneando historial** — palabra **{self.counter.raw_word}**",
                    f"`{bar}` **{completed_channels}/{total_channels}** canales ({percentage:.0f}%)",
                    (
                        f"📄 Mensajes revisados: **{total_messages + live_messages:,}**"
                        f" · 🎯 Coincidencias: **{total_occurrences + live_occurrences:,}**"
                    ),
                ]
                if current_channel_name:
                    lines.append(
                        f"📺 Canal actual: **#{current_channel_name}** "
                        f"({current_channel_index}/{total_channels})"
                    )
                    if live_channel_percent is not None:
                        channel_bar = _format_progress_bar(
                            int(live_channel_percent * 100), 100
                        )
                        lines.append(
                            f"`{channel_bar}` **{live_channel_percent * 100:.0f}%** "
                            f"del canal (aprox.) · {live_messages:,} mensajes revisados"
                        )
                return "\n".join(lines)

            try:
                status_msg = await ctx.send(build_status_text())
            except Exception:
                self._scan_stop_events.pop(ctx.guild.id, None)
                self._scanning_guilds.discard(ctx.guild.id)
                raise

            async def render_status() -> None:
                try:
                    await status_msg.edit(content=build_status_text())
                except discord.HTTPException:
                    pass

            async def status_updater() -> None:
                # Las ediciones van en segundo plano: si Discord responde 429, el
                # reintento de discord.py no frena el escaneo. 10 s evita el límite.
                while True:
                    await asyncio.sleep(10.0)
                    await render_status()

            async def on_channel_progress(
                messages_scanned: int,
                occurrences_found: int,
                channel_percent: float | None,
            ) -> None:
                nonlocal live_messages, live_occurrences, live_channel_percent
                live_messages = messages_scanned
                live_occurrences = occurrences_found
                live_channel_percent = channel_percent

            status_task = asyncio.create_task(status_updater())

            async def stop_status_updater() -> None:
                if not status_task.done():
                    status_task.cancel()
                try:
                    await status_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.exception("Error en el actualizador de progreso del escaneo")

            try:
                for index, target_channel in enumerate(channels, start=1):
                    if stop_event.is_set():
                        cancelled = True
                        break

                    current_channel_index = index
                    current_channel_name = target_channel.name
                    live_messages = 0
                    live_occurrences = 0
                    live_channel_percent = 0.0

                    status, msgs, hits = await self._scan_channel_history(
                        ctx.guild.id,
                        target_channel,
                        progress=on_channel_progress,
                        stop_event=stop_event,
                    )
                    total_messages += msgs
                    total_occurrences += hits
                    live_messages = 0
                    live_occurrences = 0
                    live_channel_percent = None

                    if status == "cancelado":
                        cancelled = True
                        break
                    if status == "escaneado":
                        scanned_channels += 1
                    elif status == "ya_escaneado":
                        already_scanned += 1
                    else:
                        skipped_permissions += 1

                    completed_channels += 1

                await stop_status_updater()
                elapsed = time.monotonic() - started_at
                if cancelled:
                    title = f"⏹️ Escaneo cancelado — \"{self.counter.raw_word}\""
                    color = discord.Color.orange()
                else:
                    title = f"✅ Escaneo de historial completado — \"{self.counter.raw_word}\""
                    color = discord.Color.green()
                embed = discord.Embed(title=title, color=color)
                embed.add_field(name="Canales escaneados", value=str(scanned_channels), inline=True)
                embed.add_field(name="Ya escaneados antes", value=str(already_scanned), inline=True)
                embed.add_field(name="Sin permisos", value=str(skipped_permissions), inline=True)
                embed.add_field(name="Mensajes revisados", value=f"{total_messages:,}", inline=True)
                embed.add_field(name="Apariciones sumadas", value=f"{total_occurrences:,}", inline=True)
                embed.add_field(name="Duración", value=f"{elapsed:.1f} s", inline=True)
                await status_msg.edit(content=None, embed=embed)
            except Exception:
                await stop_status_updater()
                logger.exception("Error durante el escaneo del historial en guild %s", ctx.guild.id)
                try:
                    await status_msg.edit(
                        content=(
                            "❌ Ocurrió un error durante el escaneo. El progreso guardado hasta el último lote "
                            "se conservó; puedes volver a ejecutar `/escanear` para continuar sin duplicar."
                        )
                    )
                except discord.HTTPException:
                    pass
                raise
            finally:
                await stop_status_updater()
                self._scan_stop_events.pop(ctx.guild.id, None)
                self._scanning_guilds.discard(ctx.guild.id)

        @self.hybrid_command(
            name="detener",
            aliases=["stopscan"],
            description="Detiene el escaneo de historial en curso (exclusivo para el dueño del bot).",
        )
        async def stop_scan_command(ctx: commands.Context) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            if not self.config.owner_ids:
                await ctx.send(
                    "⚠️ No hay `OWNER_IDS` configurado en `.env`. Agrégalo para habilitar este comando."
                )
                return

            if ctx.author.id not in self.config.owner_ids:
                await ctx.send("❌ Este comando es exclusivo para el dueño del bot.")
                return

            stop_event = self._scan_stop_events.get(ctx.guild.id)
            if stop_event is None:
                await ctx.send("ℹ️ No hay ningún escaneo en curso en este servidor.")
                return

            stop_event.set()
            await ctx.send(
                "⏹️ Deteniendo el escaneo... Se guardará el progreso del lote actual y se detendrá en breve."
            )

        @self.hybrid_command(
            name="ping",
            description="Menciona a un usuario cada 3 segundos (solo usuarios autorizados).",
        )
        @app_commands.describe(
            miembro="Usuario al que se mencionará",
            mensaje="Mensaje que se enviará junto con la mención",
        )
        async def ping_command(
            ctx: commands.Context,
            miembro: discord.Member,
            *,
            mensaje: str = "",
        ) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            if not self._can_use_ping(ctx.author.id):
                await ctx.send(
                    "❌ No estás autorizado para usar este comando. "
                    "Pide al dueño que agregue tu ID a `PING_ALLOWED`.",
                    ephemeral=True,
                )
                return

            if miembro.bot:
                await ctx.send("❌ No puedo mencionar a un bot.", ephemeral=True)
                return

            mensaje = mensaje.strip()
            if len(_build_ping_content(miembro.mention, mensaje)) > 2000:
                await ctx.send(
                    "❌ El mensaje es demasiado largo (máximo 2000 caracteres "
                    "incluyendo la mención).",
                    ephemeral=True,
                )
                return

            if (
                self.config.allowed_channel_ids
                and ctx.channel.id not in self.config.allowed_channel_ids
            ):
                await ctx.send(
                    "⚠️ Este canal no está incluido en `ALLOWED_CHANNEL_IDS`.",
                    ephemeral=True,
                )
                return

            me = ctx.guild.me
            if me is not None and not ctx.channel.permissions_for(me).send_messages:
                await ctx.send(
                    "❌ No tengo permiso para enviar mensajes en este canal.",
                    ephemeral=True,
                )
                return

            limit_text = "máx. 5 minutos o 100 mensajes"
            target_name = discord.utils.escape_markdown(miembro.display_name)
            async with self._ping_lock:
                previous = await self._stop_active_ping()

                if previous is None:
                    await ctx.send(
                        f"✅ Empezaré a mencionar a **{target_name}** cada 3 s "
                        f"({limit_text}). Usa `{self.config.command_prefix}pingstop` "
                        f"para detenerlo."
                    )
                else:
                    previous_requester = discord.utils.escape_markdown(
                        previous.requester_name
                    )
                    previous_target = discord.utils.escape_markdown(
                        previous.target_name
                    )
                    await ctx.send(
                        f"🔄 Detuve el ping anterior de **{previous_requester}** hacia "
                        f"**{previous_target}** y ahora mencionaré a **{target_name}** "
                        f"cada 3 s ({limit_text}). "
                        f"Usa `{self.config.command_prefix}pingstop` para detenerlo."
                    )

                session = _PingSession(
                    requester_id=ctx.author.id,
                    requester_name=ctx.author.display_name,
                    target_id=miembro.id,
                    target_name=miembro.display_name,
                    channel_id=ctx.channel.id,
                    stop_event=asyncio.Event(),
                )
                self._active_ping = session
                session.task = asyncio.create_task(
                    self._ping_loop(ctx.channel, miembro, mensaje, session)
                )

        @self.hybrid_command(
            name="pingstop",
            description="Detiene el ping activo.",
        )
        async def ping_stop_command(ctx: commands.Context) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            if not self._can_use_ping(ctx.author.id):
                await ctx.send(
                    "❌ No estás autorizado para usar este comando.",
                    ephemeral=True,
                )
                return

            async with self._ping_lock:
                session = self._active_ping
                if session is None:
                    await ctx.send("ℹ️ No hay ningún ping activo.")
                    return

                if (
                    ctx.author.id not in self.config.owner_ids
                    and ctx.author.id != session.requester_id
                ):
                    await ctx.send(
                        "❌ Solo quien inició el ping o el dueño puede detenerlo.",
                        ephemeral=True,
                    )
                    return

                stopped = await self._stop_active_ping()

            sent = stopped.sent if stopped is not None else 0
            await ctx.send(f"⏹️ Ping detenido ({sent} mensajes enviados).")

        @self.command(name="remove", aliases=["borrar"])
        async def remove_command(ctx: commands.Context, *args: str) -> None:
            if ctx.guild is None:
                await ctx.send("Este comando solo funciona dentro de un servidor.")
                return

            if not self.config.owner_ids:
                await ctx.send(
                    "⚠️ No hay `OWNER_IDS` configurado en `.env`. "
                    "Agrégalo para habilitar este comando.",
                    ephemeral=True,
                )
                return

            if ctx.author.id not in self.config.owner_ids:
                await ctx.send(
                    "❌ Este comando es exclusivo para el dueño del bot.",
                    ephemeral=True,
                )
                return

            try:
                user_id, amount = _parse_remove_args(args)
            except ValueError as exc:
                await ctx.send(f"❌ {exc}", ephemeral=True)
                return

            channel = ctx.channel
            if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                await ctx.send(
                    "❌ Este comando solo funciona en canales de texto.",
                    ephemeral=True,
                )
                return

            if (
                self.config.allowed_channel_ids
                and channel.id not in self.config.allowed_channel_ids
            ):
                await ctx.send(
                    "⚠️ Este canal no está incluido en `ALLOWED_CHANNEL_IDS`.",
                    ephemeral=True,
                )
                return

            me = ctx.guild.me
            if me is not None:
                perms = channel.permissions_for(me)
                if not (
                    perms.manage_messages
                    and perms.read_message_history
                    and perms.send_messages
                ):
                    await ctx.send(
                        "❌ Necesito los permisos **Gestionar mensajes**, "
                        "**Leer el historial de mensajes** y **Enviar mensajes** "
                        "en este canal.",
                        ephemeral=True,
                    )
                    return

            targets: list[discord.Message] = []
            scanned = 0
            async with ctx.typing():
                async for message in channel.history(limit=None):
                    scanned += 1
                    if user_id is None or message.author.id == user_id:
                        targets.append(message)
                        if len(targets) >= amount:
                            break
                    if scanned >= _REMOVE_MAX_SCANNED:
                        break

            if not targets:
                if user_id is None:
                    await ctx.send("ℹ️ No encontré mensajes para borrar en este canal.")
                else:
                    await ctx.send(
                        "ℹ️ No encontré mensajes de ese usuario en "
                        f"{scanned:,} mensajes revisados."
                    )
                return

            deleted, failed = await self._delete_messages(channel, targets)

            if user_id is None:
                target_label = "todos los usuarios"
            else:
                member = ctx.guild.get_member(user_id)
                if member is not None:
                    target_label = (
                        f"**{discord.utils.escape_markdown(member.display_name)}**"
                    )
                else:
                    target_label = f"`{user_id}`"

            if deleted == 0:
                await ctx.send(
                    "❌ No pude eliminar ningún mensaje. Verifica mis permisos "
                    "y que los mensajes no estén protegidos."
                )
                return

            result = (
                f"🗑️ Eliminé **{deleted}** mensaje(s) de {target_label} "
                "en este canal."
            )
            if failed:
                result += (
                    f" No pude borrar **{failed}** (posiblemente demasiado "
                    "antiguos o sin permisos)."
                )
            if len(targets) < amount:
                result += (
                    f" Solo encontré **{len(targets)}** de los {amount} solicitados."
                )
            if scanned >= _REMOVE_MAX_SCANNED and len(targets) < amount:
                result += (
                    f" Revisé como máximo {_REMOVE_MAX_SCANNED:,} mensajes."
                )
            await ctx.send(result, delete_after=3.0)

    async def _scan_channel_history(
        self,
        guild_id: int,
        channel: discord.TextChannel,
        progress: ProgressCallback | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> tuple[str, int, int]:
        if stop_event is not None and stop_event.is_set():
            return "cancelado", 0, 0

        me = channel.guild.me
        if me is not None:
            perms = channel.permissions_for(me)
            if not (perms.view_channel and perms.read_message_history):
                return "sin_permisos", 0, 0

        default_anchor_id = discord.utils.time_snowflake(discord.utils.utcnow())
        should_scan, before_id, progress_upper_id = await asyncio.to_thread(
            self.db.prepare_channel_backfill,
            guild_id,
            channel.id,
            self.counter.normalized_word,
            default_anchor_id,
        )
        if not should_scan:
            return "ya_escaneado", 0, 0

        if stop_event is not None and stop_event.is_set():
            return "cancelado", 0, 0

        oldest_message_id: int | None = None
        try:
            async for oldest_message in channel.history(limit=1, oldest_first=True):
                oldest_message_id = oldest_message.id
        except discord.Forbidden:
            return "sin_permisos", 0, 0

        batch_counts: dict[int, int] = defaultdict(int)
        batch_size = 0
        oldest_msg_id: int | None = None
        messages_scanned = 0
        occurrences_found = 0

        try:
            async for msg in channel.history(
                limit=None,
                before=discord.Object(id=before_id),
                oldest_first=False,
            ):
                if stop_event is not None and stop_event.is_set():
                    if batch_counts or oldest_msg_id is not None:
                        await asyncio.to_thread(
                            self.db.commit_backfill_batch,
                            guild_id,
                            channel.id,
                            self.counter.normalized_word,
                            dict(batch_counts),
                            oldest_msg_id,
                            False,
                        )
                    return "cancelado", messages_scanned, occurrences_found

                messages_scanned += 1
                batch_size += 1
                oldest_msg_id = msg.id

                if not msg.author.bot and msg.content and not self._is_prefix_command_text(msg.content):
                    hits = self.counter.count_occurrences(msg.content)
                    if hits > 0:
                        batch_counts[msg.author.id] += hits
                        occurrences_found += hits

                if progress is not None and messages_scanned % 50 == 0:
                    await progress(
                        messages_scanned,
                        occurrences_found,
                        _estimate_channel_progress(
                            progress_upper_id,
                            msg.id,
                            oldest_message_id,
                        ),
                    )

                if batch_size >= 500:
                    await asyncio.to_thread(
                        self.db.commit_backfill_batch,
                        guild_id,
                        channel.id,
                        self.counter.normalized_word,
                        dict(batch_counts),
                        oldest_msg_id,
                        False,
                    )
                    batch_counts.clear()
                    batch_size = 0
        except discord.Forbidden:
            if batch_counts or oldest_msg_id is not None:
                await asyncio.to_thread(
                    self.db.commit_backfill_batch,
                    guild_id,
                    channel.id,
                    self.counter.normalized_word,
                    dict(batch_counts),
                    oldest_msg_id,
                    False,
                )
            return "sin_permisos", messages_scanned, occurrences_found

        await asyncio.to_thread(
            self.db.commit_backfill_batch,
            guild_id,
            channel.id,
            self.counter.normalized_word,
            dict(batch_counts),
            oldest_msg_id,
            True,
        )
        return "escaneado", messages_scanned, occurrences_found

    async def on_command_error(
        self,
        ctx: commands.Context,
        error: commands.CommandError,
    ) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.MissingRequiredArgument):
            if ctx.command is not None and ctx.command.qualified_name == "ping":
                await ctx.send(
                    f"❌ Uso: `{self.config.command_prefix}ping @usuario [mensaje]`"
                )
            else:
                await ctx.send(
                    f"❌ Falta el argumento `{error.param.name}`. "
                    f"Usa `{self.config.command_prefix}ayuda` para ver el formato."
                )
            return
        if isinstance(
            error,
            (commands.UserNotFound, commands.MemberNotFound, commands.ChannelNotFound),
        ):
            await ctx.send("❌ No encontré ese usuario o canal en el servidor.")
            return
        if isinstance(error, commands.BadArgument):
            await ctx.send("❌ Argumento inválido. Usa `/ayuda` para ver el formato.")
            return
        logger.exception("Error inesperado ejecutando comando %s", ctx.command, exc_info=error)

