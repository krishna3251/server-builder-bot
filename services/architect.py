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
    lower = brief.casefold()
    source = "LOCAL"
    if use_ai:
        schema, source, warnings = await intelligence_planner.plan_request(guild, actor, brief)
    if source != "AI_PLANNER":
        # The planner also guesses "new-channel" for an unrecognized mention of chat.
        # Keep explicit drafts, never its generic channel or whole-server fallback.
        channel = re.fullmatch(r"(?:ek )?(?:(voice|text) )?channel ([\w-]{1,80}) (?:banao|bana do)", lower)
        english = re.fullmatch(
            r"(?:make|create|add|new) (?:a )?(?:(voice|text) )?channel (?:named |called )?([\w-]{1,80})", lower)
        match = channel or english
        resource = re.search(r"\b(?:channel|category)\b", lower)
        # "Valorant server with a voice channel" requests a template, whereas
        # "create channel gaming-server" must stay a single resource.
        template = re.search(r"(?<![\w-])(?:server|template)(?![\w-])", lower)
        explicit = re.search(r"\b(?:make|create|add|new)\s+(?:a\s+)?(?:(?:voice|text|forum|stage)\s+)?"
                             r"(?:channel|category)\s+\S", lower)
        template_detail = resource and template and not explicit and template.start() < resource.start()
        private = match and any(term in match[2] for term in ("staff", "private", "mod-", "ticket"))
        if match and (channel or private or source != "RULE_BASED"):
            room = {"type": match[1] or "text", "name": match[2]}
            category = {"name": "CHANNELS", "channels": [room]}
            if private:
                category["permission_overwrites"] = [{"role": "@everyone", "deny": ["view_channel"]}]
            schema = {"categories": [category]}
            source = "LOCAL"
        elif not template_detail and (resource or source == "RULE_BASED"):
            if source != "RULE_BASED" or not explicit:
                raise ValueError("Specify one category or channel name.")
        elif source != "TEMPLATE_PRESET" or "creator" in lower or "professional" in lower:
            # The built-in planner substitutes community for missing templates.
            topic = next((term for term in ("esports", "valorant", "anime", "gaming", "creator",
                                             "study", "padhai", "community", "business", "professional")
                          if term in lower), None)
            if not topic:
                raise ValueError("Try 'channel scrims banao', 'create voice channel lounge' or 'Valorant server'.")
            aliases = {"valorant": "esports", "padhai": "study", "professional": "business"}
            schema = catalog_plan(aliases.get(topic, topic))
            source = "LOCAL"
        if source == "LOCAL":
            warnings = ["AI unavailable. Review the offline draft."] if use_ai else []
        if template_detail:
            warnings.append("Base template only. Check the requested channels and categories before approval.")
    checked = schema_validator.parse_and_validate(schema)
    if schema_validator.check_security(checked):
        warnings.append("Elevated grants removed. Check the proposed roles.")
    if checked.get("auto_assign"):
        warnings.append("Manager drafts omit automatic assignments.")
        checked.pop("auto_assign")
    return reduced_permissions(checked), source, warnings
