"""Analytics cog — tracks messages, commands, member joins/leaves."""

from __future__ import annotations

from utils.interactions import acknowledged, respond

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

import aiofiles
import discord
from discord import app_commands
from discord.ext import commands

import config
from services.embed_service import info_embed
from services.error_service import report_error
from utils.storage import write_json_atomic
from utils.decorators import guild_only

log = logging.getLogger("cogs.analytics")

_data: dict[str, Any] = {}
_loaded: bool = False
_dirty: bool = False
_data_lock = asyncio.Lock()
_writer_task: asyncio.Task[None] | None = None


async def _ensure_loaded() -> None:
    global _data, _loaded
    if _loaded:
        return
    if os.path.exists(config.ANALYTICS_FILE):
        try:
            async with aiofiles.open(config.ANALYTICS_FILE, "r", encoding="utf-8") as f:
                raw = await f.read()
                _data = json.loads(raw) if raw.strip() else {}
        except Exception as exc:
            log.warning("Could not load analytics: %s", exc)
            raise RuntimeError("Analytics could not be read; refusing to overwrite it.") from exc
    _loaded = True


async def _save() -> None:
    await write_json_atomic(config.ANALYTICS_FILE, _data)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _guild_key(guild_id: int) -> str:
    return str(guild_id)


async def _inc(guild_id: int, section: str, key: str, amount: int = 1) -> None:
    """Update in-memory counters; disk writes are batched by the background task."""
    global _dirty
    async with _data_lock:
        await _ensure_loaded()
        gk = _guild_key(guild_id)
        if gk not in _data:
            _data[gk] = {}
        if section not in _data[gk]:
            _data[gk][section] = {}
        _data[gk][section][key] = _data[gk][section].get(key, 0) + amount
        _dirty = True


async def _flush_if_dirty() -> None:
    global _dirty
    async with _data_lock:
        if _dirty:
            await _save()
            _dirty = False


async def _periodic_writer() -> None:
    """Persist counters every 15 seconds instead of writing once per message."""
    try:
        while True:
            await asyncio.sleep(15)
            try:
                await _flush_if_dirty()
            except Exception as exc:
                report_error(exc, context="Analytics flush; will retry")
    except asyncio.CancelledError:
        await _flush_if_dirty()
        raise


def _ascii_bar(value: int, max_value: int, width: int = 15) -> str:
    if max_value == 0:
        return "\u2591" * width
    filled = int((value / max_value) * width)
    return "\u2588" * filled + "\u2591" * (width - filled)


class AnalyticsCog(commands.Cog, name="Analytics"):
    """Server analytics with message, member, and command tracking."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        global _writer_task
        if _writer_task is None or _writer_task.done():
            _writer_task = asyncio.create_task(_periodic_writer(), name="analytics-json-writer")

    async def cog_unload(self) -> None:
        global _writer_task
        task = _writer_task
        _writer_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    # ── Event listeners ───────────────────────────────────────────────────
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        await _inc(message.guild.id, "messages", _today())

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await _inc(member.guild.id, "joins", _today())

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await _inc(member.guild.id, "leaves", _today())

    @commands.Cog.listener()
    async def on_app_command_completion(
        self, interaction: discord.Interaction, command: app_commands.Command  # type: ignore[type-arg]
    ) -> None:
        if interaction.guild:
            await _inc(interaction.guild.id, "commands", command.name)

    # ── /analytics ────────────────────────────────────────────────────────
    analytics_group = app_commands.Group(name="analytics", description="Server analytics")

    @analytics_group.command(name="messages", description="Messages sent per day (last 7 days).")
    @guild_only()
    @acknowledged(ephemeral=False)
    @app_commands.guild_only()
    async def analytics_messages(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        await _ensure_loaded()
        gk = _guild_key(interaction.guild.id)
        msgs = _data.get(gk, {}).get("messages", {})

        # Last 7 days
        from datetime import timedelta
        days: list[str] = []
        today = datetime.now(timezone.utc).date()
        for i in range(6, -1, -1):
            d = (today - timedelta(days=i)).strftime("%Y-%m-%d")
            days.append(d)

        values = [msgs.get(d, 0) for d in days]
        max_val = max(values) if values else 1

        lines: list[str] = []
        for d, v in zip(days, values):
            bar = _ascii_bar(v, max_val)
            lines.append(f"`{d[5:]}` {bar} **{v}**")

        em = info_embed(
            "📊 Message activity",
            "Daily message volume across the last seven days.\n\n" + ("\n".join(lines) or "No data yet."),
        )
        em.add_field(name="7-day total", value=f"**{sum(values):,}**", inline=True)
        em.add_field(name="Daily average", value=f"**{sum(values) // max(len(values), 1):,}**", inline=True)
        em.add_field(name="Peak day", value=f"**{max(values) if values else 0:,}**", inline=True)
        await respond(interaction, embed=em)

    @analytics_group.command(name="members", description="Join/leave trend (last 7 days).")
    @guild_only()
    @acknowledged(ephemeral=False)
    @app_commands.guild_only()
    async def analytics_members(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        await _ensure_loaded()
        gk = _guild_key(interaction.guild.id)
        joins = _data.get(gk, {}).get("joins", {})
        leaves = _data.get(gk, {}).get("leaves", {})

        from datetime import timedelta
        today = datetime.now(timezone.utc).date()
        first_day = today - timedelta(days=6)
        if first_day.month == today.month:
            date_range = f"{first_day.day}–{today.day} {today:%B}"
        elif first_day.year == today.year:
            date_range = f"{first_day.day} {first_day:%B} – {today.day} {today:%B}"
        else:
            date_range = f"{first_day.day} {first_day:%B %Y} – {today.day} {today:%B %Y}"

        lines: list[str] = []
        total_joins = total_leaves = 0
        for offset in range(7):
            day = first_day + timedelta(days=offset)
            key = day.isoformat()
            joined = joins.get(key, 0)
            left = leaves.get(key, 0)
            total_joins += joined
            total_leaves += left
            lines.append(f"{day:%b} {day.day} · {joined:,} joined, {left:,} left")

        net_change = total_joins - total_leaves
        net_label = f"{net_change:+,}".replace("-", "−") if net_change else "0"
        member_label = "member" if abs(net_change) == 1 else "members"
        em = info_embed(
            "Weekly Member Activity",
            f"*{date_range} · UTC*\n\n"
            f"**{net_label} {member_label} this week**\n"
            f"{total_joins:,} joined · {total_leaves:,} left\n\n"
            "**Daily breakdown**\n" + "\n".join(lines),
        )
        em.colour = discord.Colour(0x64748B)
        await respond(interaction, embed=em)

    @analytics_group.command(name="commands", description="Most used commands.")
    @guild_only()
    @acknowledged(ephemeral=False)
    @app_commands.guild_only()
    async def analytics_commands(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        await _ensure_loaded()
        gk = _guild_key(interaction.guild.id)
        cmds: dict[str, int] = _data.get(gk, {}).get("commands", {})

        if not cmds:
            em = info_embed("📊 Command usage", "No command usage has been recorded yet.")
            return await respond(interaction, embed=em)

        sorted_cmds = sorted(cmds.items(), key=lambda item: item[1], reverse=True)[:10]
        max_val = max(sorted_cmds[0][1], 1)
        lines = [
            f"`/{name}`  {_ascii_bar(count, max_val, width=12)}  **{count:,}**"
            for name, count in sorted_cmds
        ]
        em = info_embed(
            "📊 Command usage",
            "Most-used commands recorded by this bot.\n\n" + "\n".join(lines),
        )
        em.add_field(name="Tracked commands", value=str(len(cmds)), inline=True)
        em.add_field(name="Total uses", value=f"{sum(cmds.values()):,}", inline=True)
        await respond(interaction, embed=em)

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AnalyticsCog(bot))
