"""Server builder cog — /setup_server, /setup_custom, /server_json, /generate_server."""

from __future__ import annotations

from asyncio import TimeoutError

from utils.interactions import acknowledged, respond, defer_response

import json
from services.layout_names import layout_name
from services.layout_sync import Approval, builder_settings, impact_report, project
from services.structural_history import deletion_list
import logging

import discord
from discord import app_commands
from discord.ext import commands

from services.permission_service import can_assign_role
from services.quarantine_service import QuarantineService, has_quarantine_record
from server_builder_plans import MAX_PLAN_BYTES
from server_builder_plans.schema import _resolve_permissions
from services.template_service import parse_plan, generate_plan
from services.error_service import SafeView, SafeModal, report_error
from services.embed_service import error_embed, info_embed, success_embed, warning_embed
from services.json_builder import build_server, _styled_name, _validate_schema, preflight_build


class ModernBuilderPanel(discord.ui.LayoutView):
    """Current Discord UI entry point for the existing guarded build workflows."""
    def __init__(self, cog, owner_id, command_channel_id, guild):
        super().__init__(timeout=180)
        self.cog, self.owner_id, self.command_channel_id = cog, owner_id, command_channel_id
        self.message = None
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay('## Build your community\nChoose a starting point, review the plan and apply it.'),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f'**{len(guild.channels)}** channels • **{len(guild.roles)}** roles\n'
                                   '`/create_channel` creates one channel. `/security` opens moderation setup.'),
            accent_colour=0x5865F2))
        presets = discord.ui.Button(label='Browse presets', style=discord.ButtonStyle.primary)
        presets.callback = self.open_presets
        custom = discord.ui.Button(label='Custom JSON', style=discord.ButtonStyle.secondary)
        custom.callback = self.open_custom
        ai = discord.ui.Button(label='Describe with AI', style=discord.ButtonStyle.secondary)
        ai.callback = self.open_ai
        channel = discord.ui.Button(label='Create a channel', style=discord.ButtonStyle.success)
        channel.callback = self.open_channel
        self.add_item(discord.ui.ActionRow(presets, custom, ai))
        self.add_item(discord.ui.ActionRow(channel))

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id or not interaction.guild or not interaction.user.guild_permissions.administrator:
            await respond(interaction, 'The administrator who opened this panel must use its controls.', ephemeral=True, view=None)
            return False
        return True

    async def open_presets(self, interaction):
        view = PresetPickerView(self.cog, self.owner_id, self.command_channel_id)
        await interaction.response.send_message(embed=info_embed('Choose a layout', 'Select a preset to review its roles, categories and channels.'), view=view, ephemeral=True)
        view.message = await interaction.original_response()

    async def open_custom(self, interaction):
        await interaction.response.send_modal(CustomSchemaModal(self.cog, owner_id=self.owner_id,
                                              command_channel_id=self.command_channel_id, build_label='Custom build'))

    async def open_ai(self, interaction):
        await interaction.response.send_modal(AIThemeModal(self.cog, owner_id=self.owner_id,
                                              command_channel_id=self.command_channel_id))

    async def open_channel(self, interaction):
        from cogs.security import ChannelCreateModal
        security = self.cog.bot.get_cog('Security')
        if security is None:
            return await respond(interaction, 'The security module is unavailable. Check /diagnostics.', ephemeral=True, view=None)
        await interaction.response.send_modal(ChannelCreateModal(security, self.owner_id))

    async def on_error(self, interaction, error, item):
        from services.error_service import respond_error
        await respond_error(interaction, error, context='Builder panel')

    async def on_timeout(self):
        for child in self.walk_children():
            if hasattr(child, 'disabled'):
                child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class BuilderQuickstartView(SafeView):
    """Interactive quick-start menu that opens the actual builder workflows."""

    def __init__(
        self,
        cog: "ServerBuilderCog",
        *,
        owner_id: int,
        command_channel_id: int,
    ) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.owner_id = owner_id
        self.command_channel_id = command_channel_id
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await respond(interaction,
                "This builder panel belongs to the administrator who opened it.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Choose preset", emoji="🧩", style=discord.ButtonStyle.primary, row=0)
    async def preset(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.stop()
        view = PresetPickerView(self.cog, self.owner_id, self.command_channel_id)
        await interaction.response.edit_message(
            embed=info_embed("Choose a server preset", "Select a template to review its roles, categories, and channels before anything is created."),
            view=view,
        )
        view.message = interaction.message

    @discord.ui.button(label="Custom JSON", emoji="🛠️", style=discord.ButtonStyle.secondary, row=0)
    async def custom(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            CustomSchemaModal(
                self.cog,
                owner_id=self.owner_id,
                command_channel_id=self.command_channel_id,
                build_label="Custom build",
            )
        )

    @discord.ui.button(label="AI generator", emoji="✨", style=discord.ButtonStyle.success, row=0)
    async def ai_builder(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            AIThemeModal(
                self.cog,
                owner_id=self.owner_id,
                command_channel_id=self.command_channel_id,
            )
        )

    @discord.ui.button(label="JSON format", emoji="📄", style=discord.ButtonStyle.secondary, row=1)
    async def json_builder(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        from cogs.json_tools import JsonReferenceView, plan_card
        from services.template_service import example_plan
        schema = example_plan()
        view = JsonReferenceView(schema, interaction.user.id)
        await respond(interaction, embed=plan_card(schema), view=view, ephemeral=True)
        view.message = await interaction.original_response()

    @discord.ui.button(label="Channel guide", emoji="📚", style=discord.ButtonStyle.secondary, row=1)
    async def channel_guide(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await respond(interaction,
            embed=info_embed(
                "Channel guide",
                "Use /channel_summaries to get suggested purposes for your server's text channels. "
                "Summaries use names, existing topics, and common channel patterns.",
            ),
            ephemeral=True,
        )

    @discord.ui.button(label="Close panel", style=discord.ButtonStyle.secondary, row=1)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(embed=info_embed("Builder closed", "Open /builder_panel whenever you're ready."), view=self)

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class PresetSelect(discord.ui.Select):
    """Select a preset, then replace the menu with a preview and confirmation controls."""

    def __init__(self) -> None:
        options = [
            discord.SelectOption(label="Gaming Server", value="gaming", emoji="🎮", description="Gaming community roles and channels"),
            discord.SelectOption(label="Community Server", value="community", emoji="🌐", description="General social and community layout"),
            discord.SelectOption(label="Study Group", value="study", emoji="📚", description="Learning-focused roles and channels"),
            discord.SelectOption(label="Business / Team", value="business", emoji="💼", description="Work and team collaboration layout"),
        ]
        super().__init__(
            placeholder="Choose a server preset…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if not isinstance(view, PresetPickerView):
            return
        if interaction.user.id != view.owner_id:
            return await respond(interaction,
                "Only the person who opened this panel can choose a preset.",
                ephemeral=True,
            )
        if interaction.guild is None:
            return await respond(interaction,
                embed=error_embed("Server required", "Use this menu inside a Discord server."),
                ephemeral=True,
            )

        schema = TEMPLATES.get(self.values[0])
        if not schema:
            return await respond(interaction,
                embed=error_embed("Preset unavailable", "That preset could not be loaded."),
                ephemeral=True,
            )
        try:
            _validate_schema(schema)
        except ValueError as exc:
            return await respond(interaction,
                embed=error_embed("Invalid preset", str(exc)),
                ephemeral=True,
            )

        title = next((option.label for option in self.options if option.value == self.values[0]), "Server")
        confirm_view = CustomBuildConfirmView(
            view.cog,
            schema,
            guild=interaction.guild,
            owner_id=view.owner_id,
            command_channel_id=view.command_channel_id,
            build_label=title,
        )
        view.stop()
        await interaction.response.edit_message(embed=confirm_view.review_embed(), view=confirm_view)
        confirm_view.message = interaction.message


class PresetPickerView(SafeView):
    def __init__(self, cog: "ServerBuilderCog", owner_id: int, command_channel_id: int) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.owner_id = owner_id
        self.command_channel_id = command_channel_id
        self.add_item(PresetSelect())
        self.message = None

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await respond(interaction, "This menu belongs to the administrator who opened it.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Back to builder", emoji="↩️", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction, button):
        self.stop()
        view = BuilderQuickstartView(self.cog, owner_id=self.owner_id, command_channel_id=self.command_channel_id)
        await interaction.response.edit_message(embed=info_embed("🧱 Build your community", "Step 1 of 3 · Choose a preset, custom JSON, or AI generation."), view=view)
        view.message = interaction.message

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass



class CustomSchemaModal(SafeModal):
    def __init__(
        self,
        cog: "ServerBuilderCog",
        *,
        owner_id: int,
        command_channel_id: int,
        build_label: str,
    ) -> None:
        super().__init__(title="Build from JSON", timeout=300)
        self.cog = cog
        self.owner_id = owner_id
        self.command_channel_id = command_channel_id
        self.build_label = build_label
        self.schema_input = discord.ui.TextInput(
            label="Server schema JSON",
            placeholder='{"roles": [], "categories": [...]}',
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=4000,
        )
        self.add_item(self.schema_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await respond(interaction,
                "Only the person who opened this builder can submit the schema.",
                ephemeral=True,
            )
        try:
            raw = self.schema_input.value
            schema = parse_plan(raw)
            _validate_schema(schema)
        except (json.JSONDecodeError, ValueError) as exc:
            return await respond(interaction,
                embed=error_embed("Invalid server schema", str(exc)),
                ephemeral=True,
            )

        view = CustomBuildConfirmView(
            self.cog,
            schema,
            guild=interaction.guild,
            owner_id=interaction.user.id,
            command_channel_id=self.command_channel_id,
            build_label=self.build_label,
        )
        await respond(interaction, embed=view.review_embed(), view=view, ephemeral=True)
        try:
            view.message = await interaction.original_response()
        except discord.HTTPException:
            pass


class AIThemeModal(SafeModal):
    def __init__(self, cog: "ServerBuilderCog", *, owner_id: int, command_channel_id: int) -> None:
        super().__init__(title="Generate a server template", timeout=300)
        self.cog = cog
        self.owner_id = owner_id
        self.command_channel_id = command_channel_id
        self.theme_input = discord.ui.TextInput(
            label="What is your server about?",
            placeholder="Gaming community, anime club, study group…",
            style=discord.TextStyle.short,
            required=True,
            min_length=3,
            max_length=150,
        )
        self.add_item(self.theme_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            return await respond(interaction,
                "Only the person who opened this builder can submit the theme.",
                ephemeral=True,
            )

        from cogs.ai import _rate_limited
        if _rate_limited(interaction.user.id):
            return await respond(interaction, "AI limit reached. Try again in a minute.", ephemeral=True)
        theme = self.theme_input.value.strip()
        await defer_response(interaction, ephemeral=True, thinking=True)
        try:
            schema = await generate_plan(theme, interaction.user.id)
        except (ValueError, TimeoutError) as exc:
            return await interaction.edit_original_response(embed=error_embed("AI draft unavailable", str(exc) or "AI timed out. Try again."))

        view = CustomBuildConfirmView(
            self.cog,
            schema,
            guild=interaction.guild,
            owner_id=interaction.user.id,
            command_channel_id=self.command_channel_id,
            build_label=f"AI build · {theme[:50]}",
        )
        message = await interaction.edit_original_response(embed=view.review_embed(), view=view)
        view.message = message


class PlanSectionSelect(discord.ui.Select):
    def __init__(self):
        super().__init__(placeholder="Inspect this plan before building…", row=0, options=[
            discord.SelectOption(label="Overview", value="overview", emoji="🧱"),
            discord.SelectOption(label="Channels & categories", value="channels", emoji="📁"),
            discord.SelectOption(label="Roles & permissions", value="roles", emoji="🛡️"),
        ])

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        view.section = self.values[0]
        view.detail_page = 0
        for option in self.options:
            option.default = option.value == view.section
        view.update_navigation()
        await interaction.response.edit_message(embed=view.review_embed(), view=view)


class CustomBuildConfirmView(SafeView):
    """Owner-locked preview gate for custom and AI-generated server builds."""

    def __init__(
        self,
        cog: "ServerBuilderCog",
        schema: dict,
        *,
        owner_id: int,
        command_channel_id: int,
        clean_existing: bool = False,
        build_label: str = "Server build",
        delegate_check=None,
        guild: discord.Guild,
    ) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.schema = schema
        self.owner_id = owner_id
        self.command_channel_id = command_channel_id
        self.clean_existing = clean_existing
        self.delegate_check = delegate_check
        self.settings = builder_settings(cog.bot)
        state = self.settings.get(guild.id)
        self.approval = Approval.capture(guild, schema, state, owner_id, cleanup=clean_existing)
        self.summary = ""
        if not clean_existing:
            try:
                delta = project(guild, schema, state)
                self.summary = f"Keep {delta.kept} · {delta.count} additions or rename. No existing role assignments."
                if schema.get("auto_assign") and any(
                    r["name"] == schema["auto_assign"] for r in delta.schema["roles"]
                ):
                    self.summary += " New member role goes to eligible humans except requester and quarantined users."
            except ValueError as error:
                self.summary = f"Blocked — {error}"[:800]
                self.confirm.disabled = True
        self.started = False
        self.approved_deletions = None
        if clean_existing:
            self.remove_item(self.impact)
        self.section = "overview"
        self.detail_page = 0
        self.add_item(PlanSectionSelect())
        self.update_navigation()
        self.build_label = build_label
        self.message: discord.Message | None = None
        if clean_existing:
            for child in self.children:
                if isinstance(child, discord.ui.Button) and child.custom_id == "server_builder_confirm":
                    child.label = "Review deletions"
                    child.style = discord.ButtonStyle.danger

    @property
    def detail_page_count(self):
        entries = self.schema.get("categories" if self.section == "channels" else "roles", [])
        return max(1, (len(entries) + 4) // 5) if self.section != "overview" else 1

    def update_navigation(self):
        self.previous.disabled = self.detail_page == 0
        self.next_page.disabled = self.detail_page >= self.detail_page_count - 1

    def review_embed(self):
        embed = self.cog._schema_preview_embed(self.schema, title="Review your server plan", description="Step 2 of 3 · Inspect the plan, then confirm when ready.")
        if self.section != "overview":
            embed.clear_fields()
            entries = self.schema.get("categories" if self.section == "channels" else "roles", [])
            for entry in entries[self.detail_page * 5:(self.detail_page + 1) * 5]:
                if self.section == "channels":
                    lines = [f"{'🔊' if c.get('type') == 'voice' else '#'} {c['name']}" for c in entry.get("channels", [])]
                    value = "\n".join(lines) or "No channels"
                    if len(value) > 800:
                        value = value[:750] + "\n… Export JSON for all channels."
                else:
                    value = ", ".join(entry.get("permissions", [])) or "No extra server permissions"
                embed.add_field(name=entry['name'], value=value[:800], inline=False)
            if not entries:
                embed.description += "\nNo entries in this section."
            embed.set_footer(text=f"{self.section.title()} • Page {self.detail_page + 1}/{self.detail_page_count} • Export JSON for the complete plan")
        if self.summary and self.section == "overview":
            embed.description += "\n" + self.summary
        if self.clean_existing:
            embed.description += "\n⚠️ **Cleanup enabled: existing channels and eligible roles will be deleted.**"
        return embed

    @discord.ui.button(label="Previous", emoji="◀", style=discord.ButtonStyle.secondary, row=2)
    async def previous(self, interaction, button):
        self.detail_page = max(0, self.detail_page - 1)
        self.update_navigation()
        await interaction.response.edit_message(embed=self.review_embed(), view=self)

    @discord.ui.button(label="Next", emoji="▶", style=discord.ButtonStyle.secondary, row=2)
    async def next_page(self, interaction, button):
        self.detail_page = min(self.detail_page_count - 1, self.detail_page + 1)
        self.update_navigation()
        await interaction.response.edit_message(embed=self.review_embed(), view=self)

    def _may_confirm(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        return bool(
            guild and guild.id == self.approval.snapshot.guild_id and interaction.user.id == self.owner_id and (
                interaction.user.guild_permissions.administrator
                or (self.delegate_check and not self.clean_existing
                    and self.delegate_check(guild, interaction.user, self.schema))
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await respond(interaction,
                "Only the person who started this build can confirm it.",
                ephemeral=True,
            )
            return False
        if self.started or self.is_finished():
            await respond(interaction, "This build has already started.", ephemeral=True)
            return False
        if not self._may_confirm(interaction):
            await respond(interaction, "You no longer have permission to use this plan.", ephemeral=True)
            return False
        return True

    @discord.ui.button(
        label="Confirm build",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="server_builder_confirm",
        row=1,
    )
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.confirm_callback(interaction, button)

    async def confirm_callback(self, interaction, button):
        if self.clean_existing and self.approved_deletions is not None and button is not self.final_button:
            return await respond(interaction, "Review the deletion list first.", ephemeral=True)
        if self.started or self.is_finished():
            return await respond(interaction, "This build has already started.", ephemeral=True)
        if not self._may_confirm(interaction):
            return await respond(interaction, "You no longer have permission to confirm this build.", ephemeral=True)
        try:
            state = self.settings.get(interaction.guild.id)
            self.approval.verify(interaction.guild, self.schema, state, interaction.user.id, self.clean_existing)
            delta = None if self.clean_existing else project(interaction.guild, self.schema, state)
            preflight_build(interaction.guild, self.schema, clean_existing=self.clean_existing, delta=delta)
        except ValueError as exc:
            return await respond(interaction, embed=error_embed("Build needs attention", str(exc)), ephemeral=True)
        if self.clean_existing and self.approved_deletions is None:
            import io
            targets = deletion_list(interaction.guild, self.command_channel_id)
            self.approved_deletions = targets
            self.remove_item(self.confirm)
            confirm_delete = discord.ui.Button(label="Permanently delete & build", style=discord.ButtonStyle.danger, row=1)
            async def final_click(current):
                await self.confirm_callback(current, confirm_delete)

            self.final_button = confirm_delete
            confirm_delete.callback = final_click
            self.add_item(confirm_delete)
            for child in self.children:
                child.disabled = child not in (confirm_delete, self.cancel)
            content = json.dumps(targets, indent=2, ensure_ascii=False).encode()
            await interaction.response.edit_message(
                embed=warning_embed("Final cleanup review", f"Inspect all {len(targets)} targets in deletions.json. "
                                    "Messages and original IDs cannot be restored. Cancel to keep everything."),
                attachments=[discord.File(io.BytesIO(content), filename="deletions.json")], view=self)
            return
        self.started = True
        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(
            embed=info_embed("Build confirmed", "Preparing the server build…"),
            view=self,
        )
        await self.cog._execute_custom_build(
            interaction,
            self.schema,
            clean_existing=self.clean_existing,
            safe_channel_id=self.command_channel_id,
            build_label=self.build_label,
            approval=self.approval, authorize=lambda: self._may_confirm(interaction),
            approved_deletions=self.approved_deletions,
        )
        self.stop()

    @discord.ui.button(
        label="Cancel",
        emoji="✖️",
        style=discord.ButtonStyle.secondary,
        custom_id="server_builder_cancel",
        row=1,
    )
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.started or self.is_finished() or not self._may_confirm(interaction):
            return
        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(
            embed=info_embed("Build cancelled", "No server changes were made."),
            view=self,
        )
        self.stop()

    @discord.ui.button(label="Access impact", style=discord.ButtonStyle.secondary, row=1)
    async def impact(self, interaction, button):
        await impact_report(interaction, self.approval)

    @discord.ui.button(label="Export JSON", emoji="📄", style=discord.ButtonStyle.secondary, row=1)
    async def export(self, interaction: discord.Interaction, button: discord.ui.Button):
        import io
        data = json.dumps(self.schema, ensure_ascii=False, indent=2).encode("utf-8")
        await respond(interaction, file=discord.File(io.BytesIO(data), filename="server-plan.json"), ephemeral=True)

    async def on_timeout(self) -> None:
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(
                    embed=info_embed("Preview expired", "The preview expired before confirmation. No build was started."),
                    view=self,
                )
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass


log = logging.getLogger("cogs.server_builder")

# ── Preset server templates ──────────────────────────────────────────────────────
TEMPLATES: dict[str, dict] = {
    "gaming": {
        "server_name": None,
        "roles": [
            {"name": "Owner", "color": "gold", "hoist": True, "mentionable": False, "permissions": ["administrator"]},
            {"name": "Admin", "color": "red", "hoist": True, "mentionable": False, "permissions": ["administrator"]},
            {"name": "Moderator", "color": "green", "hoist": True, "mentionable": True, "permissions": ["kick_members", "ban_members", "manage_messages", "manage_channels"]},
            {"name": "VIP", "color": "magenta", "hoist": True, "mentionable": False, "permissions": ["send_messages", "read_messages", "embed_links", "attach_files"]},
            {"name": "Gamer", "color": "purple", "hoist": False, "mentionable": False, "permissions": ["send_messages", "read_messages", "connect", "speak"]},
            {"name": "Member", "color": "blue", "hoist": False, "mentionable": False, "permissions": ["send_messages", "read_messages"]},
        ],
        "categories": [
            {
                "name": "\U0001f4e2 INFO",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": ["read_messages"], "deny": ["send_messages"]},
                    {"role": "Admin", "allow": ["read_messages", "send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4dcrules", "topic": "Read the rules before chatting!"},
                    {
                        "type": "text", "name": "\U0001f4e3announcements", "topic": "Server announcements",
                        "permission_overwrites": [
                            {"role": "Admin", "allow": ["send_messages", "mention_everyone"], "deny": []},
                            {"role": "Moderator", "allow": ["send_messages"], "deny": []},
                        ],
                    },
                    {"type": "text", "name": "\U0001f44bwelcome", "topic": "Welcome new members!"},
                ],
            },
            {
                "name": "\U0001f4ac GENERAL",
                "channels": [
                    {"type": "text", "name": "\U0001f4acgeneral-chat", "topic": "Talk about anything"},
                    {"type": "text", "name": "\U0001f916bot-commands", "topic": "Use bot commands here"},
                    {
                        "type": "text", "name": "\U0001f5bcmedia", "topic": "Share images, videos, memes",
                        "permission_overwrites": [
                            {"role": "Member", "allow": ["read_messages", "attach_files", "embed_links"], "deny": []},
                        ],
                    },
                ],
            },
            {
                "name": "\U0001f3ae GAMING",
                "channels": [
                    {"type": "text", "name": "\U0001f3aegame-chat", "topic": "Talk about games"},
                    {"type": "text", "name": "\U0001f3c6clips-highlights", "topic": "Share your best moments"},
                    {"type": "text", "name": "\U0001f3aflooking-for-group", "topic": "Find teammates"},
                    {"type": "voice", "name": "\U0001f3ae Game Lobby", "bitrate": 96000, "user_limit": 0},
                    {
                        "type": "voice", "name": "\U0001f3ae Game Room 1", "bitrate": 96000, "user_limit": 5,
                        "permission_overwrites": [
                            {"role": "Gamer", "allow": ["connect", "speak"], "deny": []},
                        ],
                    },
                    {
                        "type": "voice", "name": "\U0001f3ae Game Room 2", "bitrate": 96000, "user_limit": 5,
                        "permission_overwrites": [
                            {"role": "Gamer", "allow": ["connect", "speak"], "deny": []},
                        ],
                    },
                ],
            },
            {
                "name": "\U0001f3b5 MUSIC & CHILL",
                "channels": [
                    {"type": "text", "name": "\U0001f3b5music-requests", "topic": "Request songs here"},
                    {
                        "type": "voice", "name": "\U0001f3b5 Music Lounge", "bitrate": 96000, "user_limit": 0,
                        "permission_overwrites": [
                            {"role": "VIP", "allow": ["connect", "speak"], "deny": []},
                            {"role": "Member", "allow": ["connect"], "deny": ["speak"]},
                        ],
                    },
                    {"type": "voice", "name": "\u2615 Chill Zone", "bitrate": 64000, "user_limit": 10},
                ],
            },
            {
                "name": "\U0001f512 STAFF",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": [], "deny": ["read_messages"]},
                    {"role": "Moderator", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "Admin", "allow": ["read_messages", "send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4cbmod-log", "topic": "Moderation logs"},
                    {"type": "text", "name": "\U0001f4acstaff-chat", "topic": "Staff discussion"},
                    {"type": "voice", "name": "\U0001f512 Staff Room", "bitrate": 64000, "user_limit": 0},
                ],
            },
        ],
        "auto_assign": "Member",
    },
    "community": {
        "server_name": None,
        "roles": [
            {"name": "Owner", "color": "gold", "hoist": True, "mentionable": False, "permissions": ["administrator"]},
            {"name": "Admin", "color": "crimson", "hoist": True, "mentionable": False, "permissions": ["administrator"]},
            {"name": "Moderator", "color": "emerald", "hoist": True, "mentionable": True, "permissions": ["kick_members", "ban_members", "manage_messages", "manage_channels"]},
            {"name": "Helper", "color": "amber", "hoist": True, "mentionable": True, "permissions": ["manage_messages"]},
            {"name": "Active Member", "color": "magenta", "hoist": False, "mentionable": False, "permissions": ["send_messages", "read_messages", "embed_links", "attach_files"]},
            {"name": "Member", "color": "blue", "hoist": False, "mentionable": False, "permissions": ["send_messages", "read_messages"]},
        ],
        "categories": [
            {
                "name": "\U0001f4cb INFORMATION",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": ["read_messages"], "deny": ["send_messages"]},
                    {"role": "Admin", "allow": ["read_messages", "send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4dcrules", "topic": "Server rules"},
                    {
                        "type": "text", "name": "\U0001f4e3announcements", "topic": "Important updates",
                        "permission_overwrites": [
                            {"role": "Admin", "allow": ["send_messages", "mention_everyone"], "deny": []},
                            {"role": "Moderator", "allow": ["send_messages"], "deny": []},
                        ],
                    },
                    {"type": "text", "name": "\U0001f4ccroles-info", "topic": "Get your roles here"},
                    {"type": "text", "name": "\U0001f44bintroductions", "topic": "Introduce yourself!"},
                ],
            },
            {
                "name": "\U0001f4ac COMMUNITY",
                "channels": [
                    {"type": "text", "name": "\U0001f4acgeneral", "topic": "Main chat"},
                    {"type": "text", "name": "\U0001f916bot-cmds", "topic": "Bot commands"},
                    {
                        "type": "text", "name": "\U0001f5bcmedia-share", "topic": "Share media",
                        "permission_overwrites": [
                            {"role": "Active Member", "allow": ["attach_files", "embed_links"], "deny": []},
                            {"role": "Member", "allow": ["read_messages"], "deny": ["attach_files"]},
                        ],
                    },
                    {"type": "text", "name": "\U0001f4a1suggestions", "topic": "Suggest improvements"},
                    {"type": "text", "name": "\U0001f4capolls", "topic": "Community polls"},
                ],
            },
            {
                "name": "\U0001f3a8 CREATIVE",
                "channels": [
                    {"type": "text", "name": "\U0001f3a8art-gallery", "topic": "Share your creations"},
                    {"type": "text", "name": "\u270dwriting", "topic": "Stories, poems, ideas"},
                    {"type": "text", "name": "\U0001f4f8photography", "topic": "Share your photos"},
                ],
            },
            {
                "name": "\U0001f50a VOICE",
                "channels": [
                    {"type": "voice", "name": "\U0001f50a General Voice", "bitrate": 96000, "user_limit": 0},
                    {"type": "voice", "name": "\U0001f3b5 Music", "bitrate": 96000, "user_limit": 0},
                    {"type": "voice", "name": "\u2615 Chill Lounge", "bitrate": 64000, "user_limit": 10},
                    {"type": "voice", "name": "\U0001f4da Study Room", "bitrate": 64000, "user_limit": 5},
                ],
            },
            {
                "name": "\U0001f512 STAFF AREA",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": [], "deny": ["read_messages"]},
                    {"role": "Moderator", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "Admin", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "Helper", "allow": ["read_messages", "send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4cbmod-log", "topic": "Moderation logs"},
                    {"type": "text", "name": "\U0001f4acstaff-chat", "topic": "Staff only"},
                    {"type": "voice", "name": "\U0001f512 Staff Voice", "bitrate": 64000},
                ],
            },
        ],
        "auto_assign": "Member",
    },
    "study": {
        "server_name": None,
        "roles": [
            {"name": "Owner", "color": "gold", "hoist": True, "mentionable": False, "permissions": ["administrator"]},
            {"name": "Admin", "color": "crimson", "hoist": True, "mentionable": False, "permissions": ["administrator"]},
            {"name": "Tutor", "color": "emerald", "hoist": True, "mentionable": True, "permissions": ["manage_messages", "kick_members"]},
            {"name": "Student", "color": "blue", "hoist": False, "mentionable": False, "permissions": ["send_messages", "read_messages"]},
        ],
        "categories": [
            {
                "name": "\U0001f4cb INFO",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": ["read_messages"], "deny": ["send_messages"]},
                    {"role": "Admin", "allow": ["read_messages", "send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4dcrules", "topic": "Read before participating"},
                    {
                        "type": "text", "name": "\U0001f4e3announcements", "topic": "Updates & schedules",
                        "permission_overwrites": [
                            {"role": "Admin", "allow": ["send_messages"], "deny": []},
                            {"role": "Tutor", "allow": ["send_messages"], "deny": []},
                        ],
                    },
                    {"type": "text", "name": "\U0001f4daresources", "topic": "Helpful links & materials"},
                ],
            },
            {
                "name": "\U0001f4ac DISCUSSION",
                "channels": [
                    {"type": "text", "name": "\U0001f4acgeneral", "topic": "Off-topic chat"},
                    {
                        "type": "text", "name": "\u2753questions", "topic": "Ask for help here",
                        "permission_overwrites": [
                            {"role": "Student", "allow": ["send_messages", "attach_files"], "deny": []},
                            {"role": "Tutor", "allow": ["send_messages", "manage_messages"], "deny": []},
                        ],
                    },
                    {"type": "text", "name": "\U0001f4ddhomework-help", "topic": "Get homework assistance"},
                    {"type": "text", "name": "\U0001f916bot-commands", "topic": "Bot commands"},
                ],
            },
            {
                "name": "\U0001f4d6 SUBJECTS",
                "permission_overwrites": [
                    {"role": "Student", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "Tutor", "allow": ["read_messages", "send_messages", "manage_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f522math", "topic": "Mathematics discussion"},
                    {"type": "text", "name": "\U0001f52cscience", "topic": "Science discussion"},
                    {"type": "text", "name": "\U0001f4bbcoding", "topic": "Programming help"},
                    {"type": "text", "name": "\U0001f4ddenglish", "topic": "English & writing"},
                ],
            },
            {
                "name": "\U0001f50a STUDY ROOMS",
                "channels": [
                    {"type": "voice", "name": "\U0001f4da Study Room 1", "bitrate": 64000, "user_limit": 5},
                    {"type": "voice", "name": "\U0001f4da Study Room 2", "bitrate": 64000, "user_limit": 5},
                    {
                        "type": "voice", "name": "\U0001f465 Group Session", "bitrate": 96000, "user_limit": 10,
                        "permission_overwrites": [
                            {"role": "Tutor", "allow": ["connect", "speak", "mute_members"], "deny": []},
                        ],
                    },
                    {"type": "voice", "name": "\U0001f3b5 Lo-Fi Study", "bitrate": 96000, "user_limit": 0},
                ],
            },
            {
                "name": "\U0001f512 STAFF",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": [], "deny": ["read_messages"]},
                    {"role": "Tutor", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "Admin", "allow": ["read_messages", "send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4cbstaff-log", "topic": "Staff logs"},
                    {"type": "text", "name": "\U0001f4actutor-chat", "topic": "Tutor discussions"},
                ],
            },
        ],
        "auto_assign": "Student",
    },
    "business": {
        "server_name": None,
        "roles": [
            {"name": "CEO", "color": "gold", "hoist": True, "mentionable": False, "permissions": ["administrator"]},
            {"name": "Manager", "color": "crimson", "hoist": True, "mentionable": True, "permissions": ["manage_channels", "manage_messages", "kick_members"]},
            {"name": "Team Lead", "color": "emerald", "hoist": True, "mentionable": True, "permissions": ["manage_messages"]},
            {"name": "Employee", "color": "blue", "hoist": False, "mentionable": False, "permissions": ["send_messages", "read_messages", "connect", "speak"]},
            {"name": "Intern", "color": "grey", "hoist": False, "mentionable": False, "permissions": ["send_messages", "read_messages"]},
        ],
        "categories": [
            {
                "name": "\U0001f4cb COMPANY",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": ["read_messages"], "deny": ["send_messages"]},
                    {"role": "CEO", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "Manager", "allow": ["send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4dcguidelines", "topic": "Company rules & policies"},
                    {
                        "type": "text", "name": "\U0001f4e3announcements", "topic": "Company announcements",
                        "permission_overwrites": [
                            {"role": "CEO", "allow": ["send_messages", "mention_everyone"], "deny": []},
                            {"role": "Manager", "allow": ["send_messages"], "deny": []},
                        ],
                    },
                    {"type": "text", "name": "\U0001f5d3schedule", "topic": "Meeting schedules"},
                ],
            },
            {
                "name": "\U0001f4bc WORK",
                "channels": [
                    {"type": "text", "name": "\U0001f4acgeneral-work", "topic": "General work discussion"},
                    {
                        "type": "text", "name": "\U0001f4cbtasks", "topic": "Task assignments & tracking",
                        "permission_overwrites": [
                            {"role": "Team Lead", "allow": ["send_messages", "manage_messages"], "deny": []},
                            {"role": "Employee", "allow": ["send_messages"], "deny": []},
                            {"role": "Intern", "allow": ["read_messages"], "deny": ["send_messages"]},
                        ],
                    },
                    {"type": "text", "name": "\U0001f4c8reports", "topic": "Weekly reports"},
                    {"type": "text", "name": "\U0001f4a1ideas", "topic": "Brainstorming & ideas"},
                ],
            },
            {
                "name": "\U0001f3e2 DEPARTMENTS",
                "permission_overwrites": [
                    {"role": "Employee", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "Team Lead", "allow": ["read_messages", "send_messages", "manage_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4bbdev-team", "topic": "Development team"},
                    {"type": "text", "name": "\U0001f3a8design-team", "topic": "Design team"},
                    {"type": "text", "name": "\U0001f4camarketing", "topic": "Marketing team"},
                    {"type": "text", "name": "\U0001f91dhr", "topic": "Human resources"},
                ],
            },
            {
                "name": "\U0001f50a MEETINGS",
                "channels": [
                    {"type": "voice", "name": "\U0001f4de Meeting Room 1", "bitrate": 96000, "user_limit": 10},
                    {"type": "voice", "name": "\U0001f4de Meeting Room 2", "bitrate": 96000, "user_limit": 10},
                    {
                        "type": "voice", "name": "\u2615 Break Room", "bitrate": 64000, "user_limit": 0,
                        "permission_overwrites": [
                            {"role": "Employee", "allow": ["connect", "speak"], "deny": []},
                            {"role": "Intern", "allow": ["connect", "speak"], "deny": []},
                        ],
                    },
                ],
            },
            {
                "name": "\U0001f512 MANAGEMENT",
                "permission_overwrites": [
                    {"role": "@everyone", "allow": [], "deny": ["read_messages"]},
                    {"role": "Manager", "allow": ["read_messages", "send_messages"], "deny": []},
                    {"role": "CEO", "allow": ["read_messages", "send_messages"], "deny": []},
                ],
                "channels": [
                    {"type": "text", "name": "\U0001f4cbmanagement-log", "topic": "Management logs"},
                    {"type": "text", "name": "\U0001f4acprivate-chat", "topic": "Management only"},
                    {"type": "voice", "name": "\U0001f512 Private Office", "bitrate": 64000},
                ],
            },
        ],
        "auto_assign": "Employee",
    },
}

class ServerBuilderCog(commands.Cog, name="Server Builder"):
    """Server generation — AI-powered or from preset templates."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    def _schema_preview_embed(
        self,
        schema: dict,
        *,
        title: str,
        description: str,
    ) -> discord.Embed:
        roles = schema.get("roles", [])
        categories = schema.get("categories", [])
        channel_count = sum(len(category.get("channels", [])) for category in categories)
        role_names = [str(role.get("name", "Unnamed")) for role in roles]
        category_lines = [
            f"• **{str(category.get('name', 'Unnamed'))[:80]}** · {len(category.get('channels', []))} channels"
            for category in categories[:8]
        ]
        if len(categories) > 8:
            category_lines.append(f"…and {len(categories) - 8} more categories")

        em = info_embed(title, description)
        em.add_field(name="Server name", value=str(schema.get("server_name") or "Keep current name")[:100], inline=True)
        em.add_field(name="Roles", value=str(len(roles)), inline=True)
        em.add_field(name="Categories", value=str(len(categories)), inline=True)
        em.add_field(name="Channels", value=str(channel_count), inline=True)
        em.add_field(
            name="Role names",
            value=(", ".join(role_names[:12]) + (f" … +{len(role_names) - 12}" if len(role_names) > 12 else ""))[:1000] or "None",
            inline=False,
        )
        em.add_field(name="Structure", value="\n".join(category_lines) or "No categories", inline=False)
        privileged = [r["name"] for r in roles if "administrator" in [p.lower() for p in r.get("permissions", [])]]
        if privileged:
            em.add_field(name="Administrator roles", value=", ".join(privileged)[:1000], inline=False)
        if schema.get("auto_assign"):
            em.add_field(name="Member role assignment", value=f"Only assign **{schema['auto_assign']}** if newly created."[:1000], inline=False)
        em.set_footer(text="Confirm to build • Cancel to leave the server unchanged")
        return em

    @staticmethod
    def _safe_command_channel_id(interaction: discord.Interaction) -> int:
        channel = interaction.channel
        if isinstance(channel, discord.Thread) and channel.parent_id:
            return channel.parent_id
        return interaction.channel_id

    @app_commands.command(
        name="builder_panel",
        description="Open the interactive server builder quick-start panel.",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    @acknowledged(ephemeral=True)
    async def builder_panel(self, interaction: discord.Interaction) -> None:
        view = ModernBuilderPanel(self, interaction.user.id, self._safe_command_channel_id(interaction), interaction.guild)
        await respond(interaction, view=view, ephemeral=True)
        try:
            view.message = await interaction.original_response()
        except discord.HTTPException:
            pass

    @staticmethod
    def _infer_channel_summary(channel_name: str, topic: str | None = None) -> str:
        if topic and topic.strip():
            return topic.strip()

        lowered = channel_name.lower()
        checks: list[tuple[tuple[str, ...], str]] = [
            (("rule",), "Read the server rules and important guidelines here."),
            (("announce", "news", "update"), "Official updates and important notices are posted here."),
            (("welcome", "intro"), "Welcome messages and introductions happen here."),
            (("bot", "cmd", "command"), "Use bot commands and automation features in this channel."),
            (("media", "gallery", "photo", "video", "art", "meme"), "Share images, videos, and media content here."),
            (("general", "chat", "talk"), "General discussion channel for day-to-day conversations."),
            (("support", "help", "question", "ticket"), "Ask questions and get support from staff and members here."),
            (("staff", "mod", "admin", "management"), "Private coordination channel for staff and moderation."),
            (("log", "audit"), "Server logs and moderation records are kept here."),
            (("voice", "lounge", "room", "meeting", "call"), "Join voice conversations and live discussions here."),
            (("music",), "Music sessions, listening parties, and music-related chat happen here."),
            (("study", "homework", "resource"), "Study resources, learning discussions, and academic help are shared here."),
        ]

        for keywords, summary in checks:
            if any(word in lowered for word in keywords):
                return summary

        return "Use this channel for discussions related to its name and category."

    async def _post_created_channel_summaries(
        self,
        guild: discord.Guild,
        schema: dict,
        actor_mention: str,
        created_channel_ids: set[int],
    ) -> tuple[int, int]:
        sent = 0
        failed = 0

        if not created_channel_ids:
            return 0, 0
        remaining = set(created_channel_ids)
        font = schema.get("channel_font") or schema.get("font") or schema.get("name_font") or schema.get("name_style")
        for cat in schema.get("categories", []):
            for ch_data in cat.get("channels", []):
                if ch_data.get("type", "text").lower() != "text":
                    continue

                channel_name = ch_data.get("name", "")
                if not channel_name:
                    continue

                styled_name = layout_name("text", _styled_name(ch_data, font))
                channel = next((c for c in guild.text_channels if c.id in remaining and c.name in (channel_name, styled_name) and c.category and c.category.name == _styled_name(cat, schema.get("category_font") or schema.get("font") or schema.get("name_font") or schema.get("name_style"))), None)
                if not channel:
                    continue
                remaining.remove(channel.id)

                if not channel.permissions_for(guild.me).send_messages:
                    failed += 1
                    continue

                summary = self._infer_channel_summary(channel_name, ch_data.get("topic"))
                msg = (
                    f"\U0001f44b Welcome to {channel.mention}!\n"
                    f"\U0001f4dd {summary}\n"
                    f"Created by {actor_mention}."
                )

                try:
                    await channel.send(msg, allowed_mentions=discord.AllowedMentions.none())
                    sent += 1
                except discord.HTTPException:
                    failed += 1

        return sent, failed + len(remaining)

    def _build_server_summary_lines(self, guild: discord.Guild) -> list[str]:
        lines: list[str] = []
        for category in guild.categories:
            text_channels = [
                ch
                for ch in guild.text_channels
                if ch.category_id == category.id
            ]
            for channel in text_channels:
                purpose = self._infer_channel_summary(channel.name, channel.topic)
                lines.append(f"{channel.mention} \u2014 {purpose}")

        uncategorized = [
            ch
            for ch in guild.text_channels
            if ch.category_id is None
        ]
        for channel in uncategorized:
            purpose = self._infer_channel_summary(channel.name, channel.topic)
            lines.append(f"{channel.mention} \u2014 {purpose}")

        return lines

    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    # /setup_server \u2014 preset template builder (NO AI needed)
    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    @app_commands.command(
        name="setup_server",
        description="Auto-setup server with roles, channels, and categories from a template.",
    )
    @app_commands.describe(
        template="Choose a server template",
        clean_existing="Delete ALL existing channels/roles first (keeps command channel)",
    )
    @app_commands.choices(
        template=[
            app_commands.Choice(name="Gaming Server", value="gaming"),
            app_commands.Choice(name="Community Server", value="community"),
            app_commands.Choice(name="Study Group", value="study"),
            app_commands.Choice(name="Business / Team", value="business"),
        ]
    )
    @app_commands.checks.has_permissions(administrator=True)
    @acknowledged(ephemeral=True)
    @app_commands.guild_only()
    async def setup_server(
        self,
        interaction: discord.Interaction,
        template: app_commands.Choice[str],
        clean_existing: bool = False,
        least_privilege: bool = True,
    ) -> None:
        if not interaction.guild:
            return

        schema = TEMPLATES.get(template.value)
        if schema and least_privilege:
            from services.layout_sync import reduced_permissions
            schema = reduced_permissions(schema)
        if not schema:
            return await respond(interaction,
                embed=error_embed("Template not found", "Choose one of the available presets and retry."),
                ephemeral=True,
            )
        try:
            _validate_schema(schema)
        except ValueError as exc:
            return await respond(interaction,
                embed=error_embed("Invalid preset", str(exc)),
                ephemeral=True,
            )

        view = CustomBuildConfirmView(
            self,
            schema,
            guild=interaction.guild,
            owner_id=interaction.user.id,
            command_channel_id=self._safe_command_channel_id(interaction),
            clean_existing=clean_existing,
            build_label=f"{template.name} preset",
        )
        await respond(interaction, embed=view.review_embed(), view=view, ephemeral=True)
        try:
            view.message = await interaction.original_response()
        except discord.HTTPException:
            pass

    # /server_json \u2014 show the JSON schema / export a template
    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    @app_commands.command(
        name="server_json",
        description="Get the JSON schema/template you can use with /setup_custom.",
    )
    @app_commands.describe(
        template="Export a preset template as JSON, or leave blank for blank schema",
    )
    @app_commands.choices(
        template=[
            app_commands.Choice(name="Minimal JSON example", value="blank"),
            app_commands.Choice(name="Creator studio", value="creator"),
            app_commands.Choice(name="Anime club", value="anime"),
            app_commands.Choice(name="Esports", value="esports"),
            app_commands.Choice(name="Gaming Server", value="gaming"),
            app_commands.Choice(name="Community Server", value="community"),
            app_commands.Choice(name="Study Group", value="study"),
            app_commands.Choice(name="Business / Team", value="business"),
        ]
    )
    @acknowledged(ephemeral=True)
    async def server_json(
        self,
        interaction: discord.Interaction,
        template: app_commands.Choice[str] | None = None,
    ) -> None:
        from cogs.json_tools import JsonReferenceView, plan_card, plan_file
        from services.template_service import example_plan
        kind = template.value if template and template.value != "blank" else "minimal"
        schema = example_plan(kind)
        view = JsonReferenceView(schema, interaction.user.id)
        await respond(interaction, embed=plan_card(schema), file=plan_file(schema), view=view, ephemeral=True)
        view.message = await interaction.original_response()

    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    # /setup_custom \u2014 build from user-provided JSON
    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    @app_commands.command(
        name="setup_custom",
        description="Build a server from your own JSON template (paste or attach .json).",
    )
    @app_commands.describe(
        json_text="Paste your server JSON here (or attach a .json file)",
        json_file="Upload a .json file with your server template",
        clean_existing="Delete ALL existing channels/roles first (keeps command channel)",
    )
    @app_commands.checks.has_permissions(administrator=True)
    @acknowledged(ephemeral=True)
    @app_commands.guild_only()
    async def setup_custom(
        self,
        interaction: discord.Interaction,
        json_text: str | None = None,
        json_file: discord.Attachment | None = None,
        clean_existing: bool = False,
    ) -> None:
        if not interaction.guild:
            return

        await defer_response(interaction, ephemeral=True, thinking=True)
        # Get JSON from either text or file
        raw_json: str | None = None
        if json_file:
            if not json_file.filename.endswith(".json"):
                return await interaction.edit_original_response(
                    embed=error_embed("Error", "Please upload a `.json` file."),
                )
            if json_file.size > MAX_PLAN_BYTES:
                return await interaction.edit_original_response(embed=error_embed("Template too large", "Upload a JSON template smaller than 256 KB."))
            try:
                raw_json = (await json_file.read()).decode("utf-8-sig")
            except UnicodeDecodeError:
                return await interaction.edit_original_response(embed=error_embed("Invalid encoding", "Save your JSON file as UTF-8 and upload it again."))
        elif json_text:
            raw_json = json_text
        else:
            return await interaction.edit_original_response(
                embed=error_embed(
                    "Error",
                    "Provide either `json_text` or attach a `.json` file.\nUse `/server_json` to get the schema.",
                ),
            )

        # Parse JSON
        try:
            schema = parse_plan(raw_json)
        except (json.JSONDecodeError, ValueError) as exc:
            return await interaction.edit_original_response(
                embed=error_embed("Invalid JSON", f"Could not parse your JSON:\n`{exc}`"),
            )

        # Validate the schema before showing a preview or touching server resources.
        if not isinstance(schema, dict):
            return await interaction.edit_original_response(
                embed=error_embed("Invalid Schema", "The JSON root must be an object."),
            )
        if not isinstance(schema.get("roles", []), list) or not isinstance(schema.get("categories", []), list):
            return await interaction.edit_original_response(
                embed=error_embed("Invalid Schema", "`roles` and `categories` must be arrays."),
            )
        if not schema.get("roles") and not schema.get("categories"):
            return await interaction.edit_original_response(
                embed=error_embed("Empty Schema", "Add at least one role or category before building."),
            )
        try:
            _validate_schema(schema)
        except ValueError as exc:
            return await interaction.edit_original_response(
                embed=error_embed("Invalid Server Plan", str(exc)),
            )

        view = CustomBuildConfirmView(
            self,
            schema,
            guild=interaction.guild,
            owner_id=interaction.user.id,
            command_channel_id=self._safe_command_channel_id(interaction),
            clean_existing=clean_existing,
            build_label="Custom build",
        )
        await interaction.edit_original_response(embed=view.review_embed(), view=view)
        try:
            view.message = await interaction.original_response()
        except discord.HTTPException:
            pass
        return

    async def _execute_custom_build(
        self,
        interaction: discord.Interaction,
        schema: dict,
        *,
        clean_existing: bool,
        safe_channel_id: int,
        approval: Approval, authorize, approved_deletions,
        build_label: str = "Server build",
        progress_msg: discord.Message | None = None,
    ) -> None:
        """Execute a custom build only after its preview is explicitly confirmed."""
        guild = interaction.guild
        if guild is None:
            return

        progress_embed = (
            warning_embed(
                "Cleaning server",
                "Removing existing channels and eligible roles as explicitly confirmed. The command channel is kept.",
            )
            if clean_existing
            else info_embed("Building server", "Starting the build…")
        )
        if progress_msg is None:
            progress_msg = await interaction.followup.send(
                embed=progress_embed,
                ephemeral=True,
                wait=True,
            )

        created_channel_ids: set[int] = set()
        structure_built = False
        partial = False

        async def finalize(role_map):
            nonlocal structure_built, partial
            structure_built = True
            assign_logs: list[str] = []
            for role_data in schema.get("roles", []):
                if _resolve_permissions(role_data.get("permissions", [])).administrator:
                    role = role_map.get(role_data.get("name", ""))
                    if role and isinstance(interaction.user, discord.Member) and can_assign_role(guild, role, actor=interaction.user):
                        try:
                            await interaction.user.add_roles(role, reason="Confirmed server build - owner role")
                            assign_logs.append(f"Assigned **{role.name}** to {interaction.user.mention}")
                        except discord.HTTPException:
                            partial = True
                            assign_logs.append(f"Could not automatically assign **{role.name}**")
                    elif role:
                        partial = True
                        assign_logs.append("Skipped Administrator assignment because the hierarchy changed.")
                    break

            auto_role_name = schema.get("auto_assign")
            auto_role = role_map.get(auto_role_name) if auto_role_name else None
            if auto_role:
                spec = next(r for r in schema["roles"] if r["name"] == auto_role_name)
                approved = _resolve_permissions(spec.get("permissions", []))

                def current_role():
                    role = guild.get_role(auto_role.id)
                    if (not authorize() or role is None or role.permissions != approved
                            or not can_assign_role(guild, role, actor=interaction.user, automated=True)):
                        raise ValueError("Automatic role or assignment authority changed.")
                    return role

                assigned = 0
                missed = 0
                for member in guild.members:
                    if (member.bot or member.id == interaction.user.id
                            or await has_quarantine_record(self.bot, member)):
                        continue
                    role = current_role()
                    try:
                        await member.add_roles(role, reason="Confirmed server build - auto-assign")
                        assigned += 1
                    except discord.HTTPException:
                        missed += 1
                if missed:
                    partial = True
                    assign_logs.append(f"Partial assignment: {missed} members could not receive the new role.")
                if assigned:
                    assign_logs.append(f"Assigned **{auto_role.name}** to **{assigned}** existing members")

            sent, failed = await self._post_created_channel_summaries(
                guild, schema, interaction.user.mention, created_channel_ids
            )
            if sent:
                assign_logs.append(f"Posted channel summaries in **{sent}** channels")
            if failed:
                partial = True
                assign_logs.append(f"Skipped/failed channel summaries in **{failed}** channels")

            return assign_logs, partial

        try:
            security = self.bot.get_cog('Security')
            journal = getattr(security, 'quarantine_service', None)
            logs, role_map = await build_server(
                guild, schema, progress_msg,
                created_channel_ids=created_channel_ids,
                clean_existing=clean_existing, safe_channel_id=safe_channel_id,
                finalize=finalize, settings=builder_settings(self.bot), approval=approval, authorize=authorize,
                actor_id=interaction.user.id, approved_deletions=approved_deletions,
                quarantine=journal if isinstance(journal, QuarantineService) else None,
            )
            result = "\n".join(logs) or "The build completed without additional log messages."
            if len(result) > 3900:
                result = result[:3900] + "\n…"
            em = (warning_embed(f"{build_label} partially completed", result) if partial
                  else success_embed(f"{build_label} complete", result))
            em.add_field(name="Created roles", value=str(len(role_map)), inline=True)
            em.add_field(name="Plan categories", value=str(len(schema.get("categories", []))), inline=True)
            em.add_field(
                name="Plan channels",
                value=str(sum(len(cat.get("channels", [])) for cat in schema.get("categories", []))),
                inline=True,
            )
            await progress_msg.edit(embed=em)
        except Exception as exc:
            log.exception("Confirmed custom setup failed: %s", exc)
            await progress_msg.edit(
                embed=error_embed(
                    "Build failed",
                    ("The server structure was created, but finalization failed.\n" if structure_built else "Inspect /server_history reconcile before retrying. Cleanup deletions cannot be restored.\n")
                    + f"Reference: `{report_error(exc, context=build_label)}`. Check /diagnostics and the bot logs.",
                )
            )

    # /channel_summaries \u2014 existing server summary in current chat
    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    @app_commands.command(
        name="channel_summaries",
        description="Post a small summary of channel purposes in this chat.",
    )
    @app_commands.checks.has_permissions(administrator=True)
    @acknowledged(ephemeral=True)
    @app_commands.guild_only()
    async def channel_summaries(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await respond(interaction,
                embed=error_embed("Error", "This command can only be used in a server."),
                ephemeral=True,
            )

        lines = self._build_server_summary_lines(interaction.guild)
        if not lines:
            return await respond(interaction,
                embed=info_embed("Channel Summaries", "No text channels found to summarize."),
                ephemeral=True,
            )

        content = "\n".join(lines)
        if len(content) > 3900:
            content = content[:3900] + "\n..."

        em = info_embed("Channel Summaries", content)
        em.set_footer(text="These summaries are generated from channel topics/names.")
        await respond(interaction, embed=em)

    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    # /generate_server \u2014 AI-powered server builder
    # \u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550\u2550
    @app_commands.command(
        name="generate_server",
        description="Generate a private draft for mandatory review before building.",
    )
    @app_commands.describe(
        theme="Describe the server theme (e.g., 'gaming community', 'study group')",
        preview="Deprecated. All drafts now require private review.",
    )
    @app_commands.checks.has_permissions(administrator=True)
    @acknowledged(ephemeral=True)
    @app_commands.guild_only()
    async def generate_server(
        self, interaction: discord.Interaction, theme: str, preview: bool = True
    ) -> None:
        if not interaction.guild:
            return
        await defer_response(interaction, thinking=True, ephemeral=True)

        from cogs.ai import _rate_limited
        if _rate_limited(interaction.user.id):
            return await respond(interaction, embed=error_embed("AI limit", "Try again in a minute."), ephemeral=True)
        try:
            schema = await generate_plan(theme, interaction.user.id)
        except (ValueError, TimeoutError) as exc:
            return await interaction.edit_original_response(embed=error_embed("AI draft unavailable", str(exc) or "AI timed out. Try again."))

        view = CustomBuildConfirmView(
            self,
            schema,
            guild=interaction.guild,
            owner_id=interaction.user.id,
            command_channel_id=self._safe_command_channel_id(interaction),
            build_label=f"AI build · {theme[:50]}",
        )
        message = await interaction.edit_original_response(embed=view.review_embed(), view=view)
        view.message = message


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ServerBuilderCog(bot))
