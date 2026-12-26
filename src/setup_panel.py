"""Single-message setup for the public SC Companion application.

Discord's Components V2 layout keeps all settings and their controls visible.
Only the channel picker changes destination; it never opens a different page.
"""
from copy import deepcopy

import discord

from src.guild_config import BOT_MODULES, normalize_module_settings

TTL = 315360000
OPTIONAL_LABELS = {"award": "Awards", "reputation": "Reputation Progress Tracker"}
ROLE_FIELDS = {"award": "manager_role_id", "reputation": "reviewer_role_id"}
ROLE_NAMES = {"award": "Award Manager", "reputation": "Reputation Reviewer"}
CHANNEL_FIELDS = {
    "award": {"panel_channel_id": "Award panel", "announcement_channel_id": "Award announcements"},
    "reputation": {"application_channel_id": "Reputation submissions",
                   "submission_channel_id": "Private reputation review queue", "activity_channel_id": "Activity"},
}


async def read_setup(bot, guild):
    stored = await bot.cache.guild_bot_settings(guild.id)
    award = await bot.cache.award_settings(guild.id)
    channels = await bot.cache.get(f"guild:{guild.id}:award-channel-settings") or {}
    reputation = await bot.cache.get(f"guild:{guild.id}:reputation-settings") or {}
    return {
        "mode": (stored or {}).get("channel_setup_mode"),
        "modules": normalize_module_settings((stored or {}).get("modules"),
                                              enabled_default=stored is None and guild.id == bot.settings.discord_guild_id),
        "award": {"enabled": bool(award["enabled"]), "manager_role_id": award.get("manager_role_id"),
                  "announcement_channel_id": award.get("announcement_channel_id"),
                  "panel_channel_id": channels.get("panel_channel_id")},
        "reputation": {"enabled": bool(reputation.get("enabled")),
                       **{key: reputation.get(key) for key in ("reviewer_role_id", *CHANNEL_FIELDS["reputation"])}},
    }


def _valid_role(role):
    return role is not None and not role.is_default() and not role.managed


def _state(snapshot, section, field):
    return snapshot["modules"][section][field] if section in BOT_MODULES else snapshot[section][field]


def _assign(snapshot, section, field, value):
    if section in BOT_MODULES:
        snapshot["modules"][section][field] = value
    else:
        snapshot[section][field] = value


def _merge_setup(initial, draft, current):
    """Apply only edits made in this panel, not stale settings from other managers."""
    result = deepcopy(current)
    if initial["mode"] != draft["mode"]:
        result["mode"] = draft["mode"]
    for section, fields in [(key, draft["modules"][key]) for key in BOT_MODULES] + [
        (name, draft[name]) for name in OPTIONAL_LABELS
    ]:
        for field in fields:
            if _state(initial, section, field) != _state(draft, section, field):
                _assign(result, section, field, _state(draft, section, field))
    # Like website setup, do not turn manually chosen destinations into
    # bot-managed channels when an administrator switches to automatic mode.
    if current["mode"] != "automatic" and result["mode"] == "automatic":
        for item in result["modules"].values():
            item["channel_id"] = item["resource_channel_id"] = None
    return result


class UnifiedAdminPanel(discord.ui.LayoutView):
    def __init__(self, guild, user_id, initial, *, optional, pilot=False, development=False,
                 draft=None, target=None, create_roles=(), notice="", errors=()):
        super().__init__(timeout=900)
        self.guild = guild
        self.user_id = user_id
        self.initial = deepcopy(initial)
        self.draft = deepcopy(draft if draft is not None else initial)
        self.optional = optional
        self.pilot = pilot
        self.development = development
        self.create_roles = set(create_roles)
        self.errors = tuple(errors)
        self.targets = {}
        for key, module in BOT_MODULES.items():
            self.targets[f"{key}:channel_id"] = (key, "channel_id", str(module["label"]))
        self.targets["trade_tools:resource_channel_id"] = ("trade_tools", "resource_channel_id", "Marketplace forum")
        if optional and not pilot:
            for section, fields in CHANNEL_FIELDS.items():
                for field, label in fields.items():
                    self.targets[f"{section}:{field}"] = (section, field, label)
        self.target = target if target in self.targets else next(iter(self.targets))
        self._render(notice)

    @classmethod
    async def open(cls, interaction, *, notice=""):
        from src.bot import _can_configure_optional_features, destination_available
        bot, guild = interaction.client, interaction.guild
        current = await read_setup(bot, guild)
        errors = []
        optional = await _can_configure_optional_features(interaction, bot)
        if optional:
            for feature, label in OPTIONAL_LABELS.items():
                if current[feature]["enabled"]:
                    err = await bot.cache.get(f"guild:{guild.id}:{feature}-setup-error")
                    if err:
                        errors.append(f"{label}: {err}")
        return cls(guild, interaction.user.id, current,
                   optional=optional,
                   pilot=guild.id == bot.settings.award_test_guild_id,
                   development=destination_available(bot.settings, guild.id),
                   notice=notice, errors=errors)

    def _button(self, label, callback, *, style=discord.ButtonStyle.secondary, disabled=False):
        button = discord.ui.Button(label=label, style=style, disabled=disabled)
        button.callback = callback
        return button

    def _render(self, notice):
        d = self.draft
        mode = d["mode"]
        mode_label = {"automatic": "Automatic", "manual": "Manual"}.get(mode, "Not chosen")
        items = [
            discord.ui.TextDisplay(f"## SC Companion Setup\n**{discord.utils.escape_markdown(self.guild.name)}**\n"
                                   "Choose channel setup, features, and roles. Save when ready. Only this server is affected."),
            discord.ui.TextDisplay(f"### Channel setup · {mode_label}"),
        ]
        choice = discord.ui.Select(placeholder="Choose how to set up channels", options=[
            discord.SelectOption(label="Automatic — bot creates channels", value="automatic", default=mode == "automatic"),
            discord.SelectOption(label="Manual — choose existing channels", value="manual", default=mode == "manual"),
        ])
        async def mode_callback(interaction):
            self.draft["mode"] = choice.values[0]
            await self._edit(interaction, "Channel mode selected. Save to apply.")
        choice.callback = mode_callback
        items.append(discord.ui.ActionRow(choice))

        options = [discord.SelectOption(label=str(module["label"]), value=key,
                   description=", ".join(f"/{command}" for command in module["commands"])[:100],
                   default=bool(d["modules"][key]["enabled"])) for key, module in BOT_MODULES.items()]
        if self.optional:
            options.extend(discord.SelectOption(label=label, value=key, default=d[key]["enabled"],
                           description="Optional server feature") for key, label in OPTIONAL_LABELS.items())
        selected = [option.label for option in options if option.default]
        items.append(discord.ui.TextDisplay("### Enabled features\n" + (", ".join(selected) if selected else "None selected")))
        features = discord.ui.Select(placeholder="Select enabled features", options=options,
                                     min_values=0, max_values=len(options), required=False)
        async def features_callback(interaction):
            enabled = set(features.values)
            for key, item in self.draft["modules"].items():
                item["enabled"] = key in enabled
            if self.optional:
                for key in OPTIONAL_LABELS:
                    self.draft[key]["enabled"] = key in enabled
            await self._edit(interaction, "Feature choices updated. Save to apply.")
        features.callback = features_callback
        items.append(discord.ui.ActionRow(features))

        # A single reusable picker covers all destinations without opening tabs
        # or exceeding Discord's 40-component limit.
        section, field, label = self.targets[self.target]
        forum = field == "resource_channel_id"
        channel_id = _state(d, section, field)
        channels_managed = (mode == "automatic" and section in BOT_MODULES)
        assigned = self.guild.get_channel(int(channel_id)) if channel_id else None
        if not isinstance(assigned, discord.ForumChannel if forum else discord.TextChannel):
            assigned = None
        shown = assigned.mention if assigned is not None else ("Automatic" if channels_managed else
                    ("Any channel" if section in BOT_MODULES and not forum else "Not assigned"))
        lines = []
        for key, (s, f, name) in self.targets.items():
            if not _state(d, s, "enabled"):
                continue
            value = _state(d, s, f)
            destination = f"<#{value}>" if value else ("Automatic" if mode == "automatic" else
                          ("Any channel" if s in BOT_MODULES and f == "channel_id" else "Not assigned"))
            lines.append(f"**{name}:** {destination}")
        items.append(discord.ui.TextDisplay("### Channel assignments\n" +
                    ("\n".join(lines) + "\n" if lines else "") + f"Selected: **{label}** — {shown}"))
        target_select = discord.ui.Select(placeholder="Choose a destination to configure", options=[
            discord.SelectOption(label=name, value=key, default=key == self.target)
            for key, (_, _, name) in self.targets.items()
        ])
        async def target_callback(interaction):
            self.target = target_select.values[0]
            await self._edit(interaction)
        target_select.callback = target_callback
        items.append(discord.ui.ActionRow(target_select))
        channel_select = discord.ui.ChannelSelect(
            placeholder=f"Choose {label.lower()}"[:150], min_values=1, max_values=1,
            channel_types=[discord.ChannelType.forum] if forum else [discord.ChannelType.text, discord.ChannelType.news],
            default_values=[discord.SelectDefaultValue(id=assigned.id, type=discord.SelectDefaultValueType.channel)]
            if assigned else [], disabled=channels_managed)
        async def channel_callback(interaction):
            _assign(self.draft, section, field, int(channel_select.values[0].id))
            await self._edit(interaction, f"{label} selected. Save to apply.")
        channel_select.callback = channel_callback
        items.append(discord.ui.ActionRow(channel_select))
        async def clear_channel(interaction):
            _assign(self.draft, section, field, None)
            await self._edit(interaction, f"{label} cleared. Save to apply.")
        items.append(discord.ui.ActionRow(self._button("Clear selected channel", clear_channel, disabled=channels_managed)))

        if self.optional:
            for key, title in OPTIONAL_LABELS.items():
                role_id = d[key][ROLE_FIELDS[key]]
                role = self.guild.get_role(int(role_id)) if role_id else None
                role_label = ("Create on save" if key in self.create_roles else role.mention if _valid_role(role)
                              else "Server owner only" if key == "award" else "Not selected")
                purpose = ("Managers review and grant awards." if key == "award" else
                           "Reviewers privately approve member screenshots. Choose a role before enabling.")
                items.append(discord.ui.TextDisplay(f"### {title} · {'Enabled' if d[key]['enabled'] else 'Disabled'}\n"
                             f"{ROLE_NAMES[key]}: {role_label}\n{purpose}"))
                picker = discord.ui.RoleSelect(placeholder=f"Choose existing {ROLE_NAMES[key].lower()}",
                          min_values=1, max_values=1, default_values=[
                              discord.SelectDefaultValue(id=role.id, type=discord.SelectDefaultValueType.role)]
                          if _valid_role(role) and key not in self.create_roles else [])
                async def role_callback(interaction, feature=key, select=picker):
                    chosen = select.values[0]
                    if not _valid_role(chosen):
                        await self._edit(interaction, "Choose a dedicated, unmanaged role, not @everyone.")
                        return
                    self.draft[feature][ROLE_FIELDS[feature]] = chosen.id
                    self.create_roles.discard(feature)
                    await self._edit(interaction, f"{ROLE_NAMES[feature]} selected. Save to apply.")
                picker.callback = role_callback
                items.append(discord.ui.ActionRow(picker))
                async def create_callback(interaction, feature=key):
                    self.create_roles.add(feature)
                    await self._edit(interaction, f"{ROLE_NAMES[feature]} will be created or reused on save.")
                async def clear_role(interaction, feature=key):
                    self.create_roles.discard(feature)
                    self.draft[feature][ROLE_FIELDS[feature]] = None
                    await self._edit(interaction, f"{ROLE_NAMES[feature]} cleared. Save to apply.")
                items.append(discord.ui.ActionRow(self._button(f"Create {ROLE_NAMES[key]}", create_callback),
                                                  self._button("Clear role", clear_role)))
        else:
            items.append(discord.ui.TextDisplay("Awards and Reputation setup requires a configured SC Companion administrator role."))
        if self.pilot:
            items.append(discord.ui.TextDisplay("The testing server retains its existing Awards and Reputation channel structure."))
        if self.errors:
            items.append(discord.ui.TextDisplay("**Setup issues:**\n" + "\n".join(self.errors)))
        items.append(discord.ui.TextDisplay("### Save setup\n" + (notice or
                "Save settings to apply changes. Save & repair also creates missing optional feature channels.")))
        items.append(discord.ui.ActionRow(self._button("Save settings", self._save, style=discord.ButtonStyle.primary),
                                          self._button("Save & repair", self._repair),
                                          self._button("Refresh", self._reload)))
        additional = [discord.ui.Button(label="Website panel", style=discord.ButtonStyle.link, url="https://sccompanion.org")]
        if self.guild.owner_id == self.user_id:
            additional.append(self._button("Admin access", self._admin_access))
            additional.append(self._button("Uninstall", self._uninstall, style=discord.ButtonStyle.danger))
        if self.development:
            from src.announcements import setup_development_announcements
            additional.append(self._button("Development announcements", setup_development_announcements))
        items.append(discord.ui.ActionRow(*additional))
        self.add_item(discord.ui.Container(*items, accent_colour=discord.Color.blurple()))

    async def interaction_check(self, interaction):
        from src.bot import GameAssistBot, _can_manage_setup, _can_configure_optional_features
        bot = interaction.client
        if (isinstance(bot, GameAssistBot) and interaction.guild_id == self.guild.id
                and interaction.user.id == self.user_id and await _can_manage_setup(interaction, bot)
                and (not self.optional or await _can_configure_optional_features(interaction, bot))):
            return True
        await interaction.response.send_message("You no longer have permission to configure this server.", ephemeral=True)
        return False

    async def _edit(self, interaction, notice=""):
        updated = UnifiedAdminPanel(self.guild, self.user_id, self.initial, optional=self.optional, pilot=self.pilot,
                                    development=self.development, draft=self.draft, target=self.target,
                                    create_roles=self.create_roles, notice=notice, errors=self.errors)
        await interaction.response.edit_message(view=updated)
        self.stop()

    async def _reload(self, interaction):
        await interaction.response.defer()
        await interaction.edit_original_response(view=await self.open(interaction, notice="Current saved settings loaded."))
        self.stop()

    async def _admin_access(self, interaction):
        from src.setup_access import AdminAccessPanel, bootstrap_permitted
        policy = await interaction.client.cache.guild_admin_access(interaction.guild.id)
        if not bootstrap_permitted(interaction, policy):
            await interaction.response.send_message("Only the server owner can change administrator roles.", ephemeral=True)
            return
        await interaction.response.edit_message(view=AdminAccessPanel(interaction.guild, interaction.user.id, policy))
        self.stop()

    async def _uninstall(self, interaction):
        from src.bot import build_uninstall_warning_embed, ConfirmBotUninstallView, _can_uninstall_bot
        if not await _can_uninstall_bot(interaction, interaction.client):
            await interaction.response.send_message("Only the server owner can uninstall SC Companion.", ephemeral=True)
            return
        await interaction.response.send_message(embed=build_uninstall_warning_embed(), view=ConfirmBotUninstallView(), ephemeral=True)

    async def _save(self, interaction):
        await self._apply(interaction, repair=False)

    async def _repair(self, interaction):
        await self._apply(interaction, repair=True)

    async def _apply(self, interaction, *, repair):
        from src.bot import _can_manage_setup, _can_configure_optional_features, _private_feature_queue
        bot, guild = interaction.client, interaction.guild
        if not await _can_manage_setup(interaction, bot):
            await interaction.response.send_message("You no longer have a configured SC Companion administrator role.", ephemeral=True)
            return
        await interaction.response.defer()
        current = await read_setup(bot, guild)
        result = _merge_setup(self.initial, self.draft, current)
        async def fail(message):
            updated = UnifiedAdminPanel(self.guild, self.user_id, self.initial, optional=self.optional,
                                        pilot=self.pilot, development=self.development, draft=self.draft,
                                        target=self.target, create_roles=self.create_roles, notice=message, errors=self.errors)
            await interaction.edit_original_response(view=updated)
            self.stop()

        if result["mode"] not in ("automatic", "manual"):
            await fail("Choose automatic or manual channel setup first.")
            return
        if guild.me is None or not guild.me.guild_permissions.manage_channels:
            await fail("SC Companion needs Manage Channels permission to finish channel setup.")
            return
        if self.optional and not await _can_configure_optional_features(interaction, bot):
            await fail("A configured SC Companion administrator role is required for optional features.")
            return
        optional_changed = self.optional and (any(result[k] != current[k] for k in OPTIONAL_LABELS) or bool(self.create_roles))
        if self.optional and (optional_changed or repair):
            if self.create_roles and not guild.me.guild_permissions.manage_roles:
                await fail("SC Companion needs Manage Roles permission to create a role. Enable it or select an existing role.")
                return
            for key in OPTIONAL_LABELS:
                role_id = result[key][ROLE_FIELDS[key]]
                if role_id and key not in self.create_roles and not _valid_role(guild.get_role(int(role_id))):
                    await fail(f"The selected {ROLE_NAMES[key]} role no longer exists or cannot be used.")
                    return
            rep = result["reputation"]
            if rep["enabled"] and not rep["reviewer_role_id"] and "reputation" not in self.create_roles:
                await fail("Choose or create a Reputation Reviewer role before enabling Reputation.")
                return
            if rep.get("submission_channel_id") and rep["submission_channel_id"] in (
                    rep.get("application_channel_id"), rep.get("activity_channel_id")):
                await fail("The private reputation review queue must be a separate channel.")
                return
            # The worker also rechecks permissions before every upload.
            # Never accept a newly selected public channel as the review queue.
            stored_rep = await bot.cache.get(f"guild:{guild.id}:reputation-settings") or {}
            queue_id = rep.get("submission_channel_id")
            if (not self.pilot and rep["enabled"] and queue_id and queue_id != stored_rep.get("managed_submission_channel_id")
                    and (rep != current["reputation"] or repair)):
                role_id = rep.get("reviewer_role_id")
                if ("reputation" in self.create_roles or not role_id or
                        not _private_feature_queue(guild, guild.get_channel(int(queue_id)), int(role_id))):
                    await fail("The selected private review queue must deny @everyone access and allow only the reviewer role and bot. Choose a private channel or clear it and use Save & repair.")
                    return
        for key, (_, field, _) in self.targets.items():
            section = key.split(":", 1)[0]
            channel_id = _state(result, section, field)
            if channel_id and channel_id != _state(current, section, field):
                expected = discord.ForumChannel if field == "resource_channel_id" else discord.TextChannel
                if not isinstance(guild.get_channel(int(channel_id)), expected):
                    await fail("One of the chosen channels is no longer available. Refresh or select another channel.")
                    return
        try:
            if self.optional:
                for key in self.create_roles:
                    name = ROLE_NAMES[key]
                    role = discord.utils.find(lambda item: _valid_role(item) and item.name.casefold() == name.casefold(), guild.roles)
                    if role is None:
                        role = await guild.create_role(name=name, permissions=discord.Permissions.none(), mentionable=True,
                                                       reason="SC Companion feature manager setup")
                    result[key][ROLE_FIELDS[key]] = role.id
                if result["award"] != current["award"]:
                    award = result["award"]
                    await bot.cache.save_award_settings(guild.id, award["enabled"], award["manager_role_id"],
                                                        interaction.user.id, award["announcement_channel_id"])
                    if not self.pilot:
                        await bot.cache.set(f"guild:{guild.id}:award-channel-settings",
                                            {"panel_channel_id": award["panel_channel_id"]}, TTL)
                if result["reputation"] != current["reputation"]:
                    stored = await bot.cache.get(f"guild:{guild.id}:reputation-settings") or {}
                    # Preserve bot-owned channel provenance and other metadata.
                    await bot.cache.set(f"guild:{guild.id}:reputation-settings", {**stored, **result["reputation"]}, TTL)
                    if not result["reputation"]["enabled"] and not self.pilot:
                        await bot.cache.clear_discord_voice_sessions(guild.id)
                        bot._activity_tracking_guilds.discard(guild.id)
                for key in OPTIONAL_LABELS:
                    if not result[key]["enabled"]:
                        continue
                    newly_enabled = not current[key]["enabled"]
                    pilot_reviewer_changed = (self.pilot and key == "reputation"
                                              and result[key]["reviewer_role_id"] != current[key]["reviewer_role_id"])
                    if repair or pilot_reviewer_changed or (self.pilot and result["mode"] == "automatic" and newly_enabled):
                        await bot.cache.set(f"guild:{guild.id}:{key}-setup-requested", True, TTL)
            await bot.cache.save_guild_bot_settings(guild.id, guild.name, result["modules"],
                                                    interaction.user.id, result["mode"])
            await bot.cache.request_public_discord_setup(guild.id)
        except discord.HTTPException:
            await fail("Discord could not finish setup. Check the bot's role and channel permissions, then refresh and retry.")
            return
        await interaction.edit_original_response(view=await self.open(interaction,
            notice="Settings saved. Channel setup is queued; refresh after Discord finishes."))
        self.stop()
