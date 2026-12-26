"""Guild-scoped, explicitly delegated SC Companion configuration access."""
from __future__ import annotations

import asyncio
import discord

ADMIN_ROLE_NAME = "SC Companion Admin"


def valid_admin_role(role) -> bool:
    return role is not None and not role.managed and not role.is_default()


def role_access_permitted(policy, *, user_id: int, owner_id: int, role_ids) -> bool:
    """An explicit policy, including owner-only, never falls back to role names."""
    return user_id == owner_id or bool(set(policy["role_ids"]).intersection(role_ids))


def bootstrap_permitted(interaction, policy) -> bool:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.id == interaction.guild.owner_id:
        return True
    return policy is None and interaction.user.guild_permissions.manage_guild


async def can_configure_public_bot(interaction, bot) -> bool:
    if (bot.settings.runtime_profile != "public" or interaction.guild is None
            or not isinstance(interaction.user, discord.Member)):
        return False
    policy = await bot.cache.guild_admin_access(interaction.guild.id)
    if policy is None:
        # Legacy configured guilds keep actual server-manager access until
        # access selection. Fresh installs must complete that step.
        return bootstrap_permitted(interaction, None) and bool(await bot.cache.guild_bot_settings(interaction.guild.id))
    return role_access_permitted(policy, user_id=interaction.user.id, owner_id=interaction.guild.owner_id,
                                 role_ids={role.id for role in interaction.user.roles if valid_admin_role(role)})


class AdminAccessPanel(discord.ui.LayoutView):
    """Select existing administrator roles, optionally create one, then continue."""
    def __init__(self, guild, user_id, policy, *, selected=None, create=False, notice=""):
        super().__init__(timeout=900)
        self.guild, self.user_id, self.policy = guild, user_id, policy
        stored_ids = (policy or {}).get("role_ids", [])
        self.selected = sorted(set(selected if selected is not None else stored_ids))
        self.create = create
        selected_roles = [guild.get_role(role_id) for role_id in self.selected]
        role_text = ", ".join(role.mention for role in selected_roles if valid_admin_role(role)) or "None selected"
        created_id = (policy or {}).get("created_role_id")
        created = guild.get_role(created_id) if created_id else None
        create_text = ("Use existing bot-created role" if valid_admin_role(created) else f"Create **{ADMIN_ROLE_NAME}**") if create else "No new role"
        title = "Step 1 — Bot administrator access" if policy is None else "Bot administrator access"
        picker = discord.ui.RoleSelect(placeholder="Select all roles that can configure SC Companion", min_values=0,
                                      max_values=25, required=False, default_values=[
            discord.SelectDefaultValue(id=role.id, type=discord.SelectDefaultValueType.role)
            for role in selected_roles if valid_admin_role(role)
        ])
        async def choose(interaction):
            if any(not valid_admin_role(role) for role in picker.values):
                await self._edit(interaction, "Choose ordinary server roles. @everyone and managed integration roles cannot be administrators.")
                return
            self.selected = [role.id for role in picker.values]
            await self._edit(interaction)
        picker.callback = choose
        toggle = discord.ui.Button(label="Create bot admin role: " + ("Yes" if create else "No"),
                                   style=discord.ButtonStyle.success if create else discord.ButtonStyle.secondary)
        async def toggle_create(interaction):
            self.create = not self.create
            await self._edit(interaction)
        toggle.callback = toggle_create
        clear = discord.ui.Button(label="Clear selected roles", style=discord.ButtonStyle.secondary)
        async def clear_selected(interaction):
            self.selected = []
            await self._edit(interaction)
        clear.callback = clear_selected
        save = discord.ui.Button(label="Save access & continue" if policy is None else "Save access",
                                 style=discord.ButtonStyle.primary)
        save.callback = self.save
        items = [
            discord.ui.TextDisplay(f"## SC Companion · {title}\n**{discord.utils.escape_markdown(guild.name)}**\n"
                                   "Choose which existing server roles may open and modify the bot's admin panel. "
                                   "You can also have SC Companion create its own administrator role."),
            discord.ui.TextDisplay(f"### Existing administrator roles\n{role_text}"),
            discord.ui.ActionRow(picker),
            discord.ui.TextDisplay(f"### Bot-created administrator role\n{create_text}\n"
                                   "This role grants permission inside SC Companion only. Assign it to trusted members yourself in Server Settings → Roles."),
            discord.ui.ActionRow(toggle, clear),
            discord.ui.TextDisplay("The server owner always retains access and can change these permissions later with /admin access. "
                                   "Choosing no roles and no new role means owner-only access. Other roles cannot manage bot setup."),
            discord.ui.TextDisplay(notice or "Review your choices before continuing. No changes have been made yet."),
            discord.ui.ActionRow(save),
        ]
        if policy is not None:
            back = discord.ui.Button(label="Back to setup", style=discord.ButtonStyle.secondary)
            async def back_callback(interaction):
                from src.setup_panel import UnifiedAdminPanel
                await interaction.response.edit_message(view=await UnifiedAdminPanel.open(interaction))
                self.stop()
            back.callback = back_callback
            items[-1].add_item(back)
        self.add_item(discord.ui.Container(*items, accent_colour=discord.Color.blurple()))

    async def interaction_check(self, interaction):
        from src.bot import GameAssistBot
        bot = interaction.client
        if (isinstance(bot, GameAssistBot) and bot.settings.runtime_profile == "public"
                and interaction.guild_id == self.guild.id and interaction.user.id == self.user_id):
            current = await bot.cache.guild_admin_access(self.guild.id)
            if bootstrap_permitted(interaction, current):
                return True
        await interaction.response.send_message("Only the owner can change saved bot administrator access.", ephemeral=True)
        return False

    async def _edit(self, interaction, notice=""):
        await interaction.response.edit_message(view=AdminAccessPanel(self.guild, self.user_id, self.policy,
            selected=self.selected, create=self.create, notice=notice))
        self.stop()

    async def save(self, interaction):
        bot, guild = interaction.client, interaction.guild
        await interaction.response.defer()
        # Serialize settings and Discord role creation across competing setup panels.
        async with bot._admin_access_locks.setdefault(guild.id, asyncio.Lock()):
            await self._save_locked(interaction)

    async def _save_locked(self, interaction):
        from src.setup_panel import UnifiedAdminPanel
        bot, guild = interaction.client, interaction.guild
        current = await bot.cache.guild_admin_access(guild.id)
        async def fail(message):
            await interaction.edit_original_response(view=AdminAccessPanel(guild, self.user_id, current,
                selected=self.selected, create=self.create, notice=message))
            self.stop()
        if not bootstrap_permitted(interaction, current):
            await interaction.edit_original_response(view=discord.ui.LayoutView().add_item(
                discord.ui.TextDisplay("Administrator access has already been configured. Ask the server owner to change it.")))
            self.stop()
            return
        if (current or {}).get("revision") != (self.policy or {}).get("revision"):
            await fail("Another administrator changed access. Review the roles and save again.")
            return
        if any(not valid_admin_role(guild.get_role(role_id)) for role_id in self.selected):
            await fail("One of the selected roles is no longer available. Remove it or choose another role.")
            return
        selected = set(self.selected)
        created_id = (current or {}).get("created_role_id")
        if self.create:
            role = guild.get_role(created_id) if created_id else None
            if not valid_admin_role(role):
                if len(selected) >= 25:
                    await fail("Select at most 24 existing roles when creating a new administrator role.")
                    return
                if guild.me is None or not guild.me.guild_permissions.manage_roles:
                    await fail("SC Companion needs Manage Roles permission to create its own role. Grant that permission or choose existing roles.")
                    return
                try:
                    # Never adopt a role based on its name, grant server-wide
                    # permissions, or assign roles to members automatically.
                    role = await guild.create_role(name=ADMIN_ROLE_NAME, permissions=discord.Permissions.none(),
                                                   mentionable=False, reason="SC Companion administrator setup")
                except discord.HTTPException:
                    await fail("Discord could not create the role. Check the bot's Manage Roles permission and try again.")
                    return
                created_id = role.id
            selected.add(role.id)
        if len(selected) > 25:
            await fail("Select at most 25 bot administrator roles.")
            return
        if not await bot.cache.save_guild_admin_access(guild.id, list(selected), created_id,
                                                       interaction.user.id, (current or {}).get("revision")):
            await fail("Access was changed by another administrator. Reopen /admin access before trying again.")
            return
        if interaction.user.id == guild.owner_id or selected.intersection(
                role.id for role in interaction.user.roles if valid_admin_role(role)):
            message = "Administrator access saved. Continue by selecting features and channel setup."
            if self.create:
                message += f" Assign <@&{created_id}> to the users who should configure the bot."
            await interaction.edit_original_response(view=await UnifiedAdminPanel.open(interaction, notice=message))
        else:
            view = discord.ui.LayoutView()
            view.add_item(discord.ui.Container(discord.ui.TextDisplay(
                "## Administrator access saved\nThe selected roles and server owner can now configure SC Companion. "
                "You do not currently hold one of those roles. Have the owner or an authorized role holder run "
                "**/setup** to continue, or ask the owner to assign you an approved role."),
                accent_colour=discord.Color.blurple()))
            await interaction.edit_original_response(view=view)
        self.stop()
