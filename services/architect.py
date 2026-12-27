"""Keep access evidence on the server. Only the user's design brief goes to AI."""
from __future__ import annotations

import re

from engines.builder.schema import schema_validator
from engines.intelligence.planner import intelligence_planner
from server_builder_plans import catalog_plan
from services.access_explainer import explain_access
from services.layout_sync import reduced_permissions


async def explain_view(guild, channel, member, hinglish=False):
    if channel.guild.id != guild.id or member.guild.id != guild.id:
        raise ValueError("Select a channel and member from this server.")
    status, evidence = await explain_access(channel, member, "view")
    tips = {
        "Denied": ("Pehle member aur role overrides check karo. Public access mat kholo." if hinglish
                   else "Check member and role overrides before changing visibility. Keep private areas private."),
        "Allowed": "Channel dikh raha hai." if hinglish else "The member can see this channel.",
    }
    return status, evidence + "\n" + tips.get(status, "Verify the channel and membership manually.")


async def propose(guild, actor, prompt, use_ai=False):
    """Return a schema for the manager's existing private approval flow."""
    brief = prompt.strip()
    if not 3 <= len(brief) <= 800:
        raise ValueError("Use 3–800 characters for a layout request.")
    if use_ai:
        schema, source, warnings = await intelligence_planner.plan_request(guild, actor, brief)
    if not use_ai or source != "AI_PLANNER":
        # A failed provider must not turn a single-channel brief into a whole server.
        lower = brief.casefold()
        channel = re.fullmatch(r"(?:ek )?(?:(voice|text) )?channel ([\w-]{1,80}) (?:banao|bana do)", lower)
        english = re.fullmatch(r"(?:make|create|add) (?:a )?(?:(voice|text) )?channel ([\w-]{1,80})", lower)
        match = channel or english
        if match:
            room = {"type": match[1] or "text", "name": match[2]}
            category = {"name": "CHANNELS", "channels": [room]}
            if any(term in match[2] for term in ("staff", "private", "mod-", "ticket")):
                category["permission_overwrites"] = [{"role": "@everyone", "deny": ["view_channel"]}]
            schema = {"categories": [category]}
        else:
            topic = next((term for term in ("esports", "valorant", "anime", "gaming", "creator",
                                             "study", "padhai", "community", "business") if term in lower), None)
            if not topic:
                raise ValueError("Try 'channel scrims banao', 'create voice channel lounge' or 'Valorant server'.")
            schema = catalog_plan({"valorant": "esports", "padhai": "study"}.get(topic, topic))
        source = "LOCAL"
        warnings = ["AI unavailable. Review the offline draft."] if use_ai else []
    checked = schema_validator.parse_and_validate(schema)
    if schema_validator.check_security(checked):
        warnings.append("Elevated grants removed. Check the proposed roles.")
    if checked.get("auto_assign"):
        warnings.append("Manager drafts omit automatic assignments.")
        checked.pop("auto_assign")
    return reduced_permissions(checked), source, warnings
