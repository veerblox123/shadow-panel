import io
import re
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands


TICKET_OPTIONS = [
    {
        "emoji": "💰",
        "label": "Buy",
        "description": "Buy a paid minecraft server and vps",
        "value": "buy",
    },
    {
        "emoji": "📝",
        "label": "Support",
        "description": "For general support",
        "value": "support",
    },
    {
        "emoji": "🔧",
        "label": "Renew",
        "description": "For renew a server",
        "value": "renew",
    },
    {
        "emoji": "🎁",
        "label": "Claim Reward",
        "description": "For claim your reward",
        "value": "claim_reward",
    },
    {
        "emoji": "🤝",
        "label": "Partnership",
        "description": "For partnership",
        "value": "partnership",
    },
]


def parse_ticket_owner_id(topic: str | None) -> int | None:
    """Extract ticket owner id from a topic string like: ticket_owner:123|type:support."""
    if not topic:
        return None
    match = re.search(r"ticket_owner:(\d+)", topic)
    return int(match.group(1)) if match else None


def parse_ticket_claimer_id(topic: str | None) -> int | None:
    """Extract claimer id from topic string like: ...|claimed_by:123"""
    if not topic:
        return None
    match = re.search(r"claimed_by:(\d+)", topic)
    return int(match.group(1)) if match else None


def upsert_topic_field(topic: str | None, key: str, value: str) -> str:
    """Add or replace a key:value field in pipe-separated channel topic metadata."""
    fields: dict[str, str] = {}
    if topic:
        for part in topic.split("|"):
            if ":" in part:
                k, v = part.split(":", 1)
                fields[k.strip()] = v.strip()

    fields[key] = value
    return "|".join(f"{k}:{v}" for k, v in fields.items())


class TicketTypeSelect(discord.ui.Select):
    def __init__(self, cog: "TicketCog") -> None:
        self.cog = cog
        options = [
            discord.SelectOption(
                label=item["label"],
                value=item["value"],
                description=item["description"],
                emoji=item["emoji"],
            )
            for item in TICKET_OPTIONS
        ]
        super().__init__(
            placeholder="Choose a ticket category...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket:category_select",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog.handle_ticket_selection(interaction, self.values[0])


class TicketPanelView(discord.ui.View):
    """Persistent view used on the public ticket panel message."""

    def __init__(self, cog: "TicketCog") -> None:
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect(cog))


class TicketActionView(discord.ui.View):
    """Persistent view for action buttons inside each ticket channel."""

    def __init__(self, cog: "TicketCog") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(
        label="Claim Ticket",
        style=discord.ButtonStyle.primary,
        emoji="🛡️",
        custom_id="ticket:claim_button",
    )
    async def claim_ticket(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ) -> None:
        await self.cog.handle_ticket_claim(interaction)

    @discord.ui.button(
        label="Close Ticket",
        style=discord.ButtonStyle.danger,
        emoji="🔒",
        custom_id="ticket:close_button",
    )
    async def close_ticket(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ) -> None:
        await self.cog.handle_ticket_close(interaction)


class TicketCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

        # Register persistent views so they keep working after bot restarts.
        self.bot.add_view(TicketPanelView(self))
        self.bot.add_view(TicketActionView(self))

    def _is_staff_or_higher_up(self, member: discord.Member) -> bool:
        allowed_role_ids = {self.bot.staff_role_id, *self.bot.higher_up_role_ids}
        return any(role.id in allowed_role_ids for role in member.roles)

    def _get_ticket_option(self, value: str) -> dict | None:
        return next((item for item in TICKET_OPTIONS if item["value"] == value), None)

    def _find_existing_ticket_channel(
        self,
        guild: discord.Guild,
        category: discord.CategoryChannel,
        user_id: int,
    ) -> discord.TextChannel | None:
        for channel in category.text_channels:
            if parse_ticket_owner_id(channel.topic) == user_id:
                return channel
        return None

    def _build_channel_name(self, category: discord.CategoryChannel, ticket_type: str) -> str:
        """Generate names like buy-001, support-002, claim-reward-001."""
        prefix = ticket_type.replace("_", "-")
        pattern = re.compile(rf"^{re.escape(prefix)}-(\d{{3}})$")

        highest = 0
        for channel in category.text_channels:
            match = pattern.match(channel.name)
            if match:
                highest = max(highest, int(match.group(1)))

        return f"{prefix}-{highest + 1:03d}"

    async def handle_ticket_selection(
        self,
        interaction: discord.Interaction,
        option_value: str,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "This menu can only be used in a server.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        category = guild.get_channel(self.bot.category_id)
        staff_role = guild.get_role(self.bot.staff_role_id)

        if not isinstance(category, discord.CategoryChannel):
            await interaction.response.send_message(
                "Ticket category is not configured correctly.",
                ephemeral=True,
            )
            return

        if staff_role is None:
            await interaction.response.send_message(
                "Staff role is not configured correctly.",
                ephemeral=True,
            )
            return

        existing = self._find_existing_ticket_channel(guild, category, interaction.user.id)
        if existing is not None:
            await interaction.response.send_message(
                f"You already have an open ticket: {existing.mention}",
                ephemeral=True,
            )
            return

        selected = self._get_ticket_option(option_value)
        if not selected:
            await interaction.response.send_message(
                "Invalid category selected.",
                ephemeral=True,
            )
            return

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            staff_role: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_messages=True,
            ),
        }

        # Higher-up roles may also access and speak in ticket from the start.
        for role_id in self.bot.higher_up_role_ids:
            role = guild.get_role(role_id)
            if role is not None:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_messages=True,
                )

        bot_member = guild.me
        if bot_member is not None:
            overwrites[bot_member] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
            )

        channel_name = self._build_channel_name(category, selected["value"])
        topic = f"ticket_owner:{interaction.user.id}|type:{selected['value']}"

        try:
            ticket_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                topic=topic,
                overwrites=overwrites,
                reason=f"Ticket created by {interaction.user} ({selected['label']})",
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "I do not have permission to create ticket channels.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "Failed to create the ticket channel. Please try again.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="POLICECLOUD - System",
            color=discord.Color.green(),
            timestamp=datetime.now(UTC),
            description=(
                f"{interaction.user.mention}, your ticket has been created successfully.\n"
                f"**Selected Category:** {selected['emoji']} {selected['label']}\n\n"
                "Please share full details, screenshots, and any relevant order/server info so staff can help faster."
            ),
        )
        embed.set_footer(text="Staff can claim this ticket using the Claim Ticket button.")

        await ticket_channel.send(
            content=f"{interaction.user.mention} {staff_role.mention}",
            embed=embed,
            view=TicketActionView(self),
        )

        await interaction.response.send_message(
            f"Your ticket has been created: {ticket_channel.mention}",
            ephemeral=True,
        )

    async def _build_transcript_file(self, channel: discord.TextChannel) -> discord.File:
        """Generate a plain-text transcript file for the ticket channel."""
        lines: list[str] = [f"Transcript for #{channel.name}", "=" * 60, ""]

        async for message in channel.history(limit=None, oldest_first=True):
            created = message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
            content = message.content or ""

            if message.attachments:
                attachment_urls = ", ".join(a.url for a in message.attachments)
                content = f"{content} [Attachments: {attachment_urls}]".strip()

            if message.embeds and not content:
                content = "[Embed message]"

            line = f"[{created}] {message.author} ({message.author.id}): {content}"
            lines.append(line)

        transcript_text = "\n".join(lines).encode("utf-8")
        return discord.File(
            io.BytesIO(transcript_text),
            filename=f"{channel.name}-transcript.txt",
        )

    async def handle_ticket_claim(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "This action can only be used inside a ticket channel.",
                ephemeral=True,
            )
            return

        channel = interaction.channel
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        if member is None:
            await interaction.response.send_message(
                "Could not verify your member permissions.",
                ephemeral=True,
            )
            return

        if not self._is_staff_or_higher_up(member):
            await interaction.response.send_message(
                "Only staff can claim tickets.",
                ephemeral=True,
            )
            return

        already_claimed_by = parse_ticket_claimer_id(channel.topic)
        if already_claimed_by is not None:
            if already_claimed_by == member.id:
                await interaction.response.send_message(
                    "You already claimed this ticket.",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    f"This ticket is already claimed by <@{already_claimed_by}>.",
                    ephemeral=True,
                )
            return

        owner_id = parse_ticket_owner_id(channel.topic)
        if owner_id is None:
            await interaction.response.send_message(
                "Ticket metadata is missing owner information.",
                ephemeral=True,
            )
            return

        owner = interaction.guild.get_member(owner_id)
        staff_role = interaction.guild.get_role(self.bot.staff_role_id)
        if owner is None or staff_role is None:
            await interaction.response.send_message(
                "Could not resolve ticket owner or staff role.",
                ephemeral=True,
            )
            return

        # Lock chat after claim: only ticket owner + claimer + higher-ups can talk.
        try:
            await channel.set_permissions(
                staff_role,
                view_channel=True,
                send_messages=False,
                read_message_history=True,
                manage_messages=True,
            )
            await channel.set_permissions(
                owner,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            )
            await channel.set_permissions(
                member,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_messages=True,
            )

            for role_id in self.bot.higher_up_role_ids:
                role = interaction.guild.get_role(role_id)
                if role is not None:
                    await channel.set_permissions(
                        role,
                        view_channel=True,
                        send_messages=True,
                        read_message_history=True,
                        manage_messages=True,
                    )

            topic = upsert_topic_field(channel.topic, "claimed_by", str(member.id))
            await channel.edit(topic=topic, reason=f"Ticket claimed by {member} ({member.id})")
        except discord.Forbidden:
            await interaction.response.send_message(
                "I do not have enough permissions to lock this ticket.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "Failed to claim ticket due to an API error.",
                ephemeral=True,
            )
            return

        claim_embed = discord.Embed(
            title="Ticket Claimed",
            color=discord.Color.blue(),
            timestamp=datetime.now(UTC),
            description=(
                f"This ticket is now claimed by {member.mention}.\n"
                "Only the ticket member, claimer, and higher-up roles can send messages now."
            ),
        )
        await channel.send(embed=claim_embed)
        await interaction.response.send_message("Ticket claimed and locked successfully.", ephemeral=True)

    async def handle_ticket_close(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "This action can only be used inside a ticket channel.",
                ephemeral=True,
            )
            return

        channel = interaction.channel
        owner_id = parse_ticket_owner_id(channel.topic)
        member = interaction.user if isinstance(interaction.user, discord.Member) else None

        if member is None:
            await interaction.response.send_message(
                "Could not verify your member permissions.",
                ephemeral=True,
            )
            return

        is_staff = self._is_staff_or_higher_up(member)
        is_owner = owner_id == member.id

        if not is_staff and not is_owner:
            await interaction.response.send_message(
                "Only the ticket owner or staff can close this ticket.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        # Send transcript before deleting the channel.
        try:
            transcript_file = await self._build_transcript_file(channel)
            target_channel_id = self.bot.transcript_channel_id or self.bot.ticket_channel_id
            target_channel = interaction.guild.get_channel(target_channel_id)

            if isinstance(target_channel, discord.TextChannel):
                close_embed = discord.Embed(
                    title="Ticket Closed",
                    color=discord.Color.red(),
                    timestamp=datetime.now(UTC),
                    description=(
                        f"**Channel:** {channel.name}\n"
                        f"**Closed by:** {member.mention}\n"
                        f"**Owner ID:** {owner_id if owner_id else 'Unknown'}"
                    ),
                )
                await target_channel.send(embed=close_embed, file=transcript_file)
        except discord.HTTPException:
            # Transcript is optional; if it fails we still close the ticket.
            pass

        try:
            await channel.delete(reason=f"Ticket closed by {member} ({member.id})")
        except discord.Forbidden:
            await interaction.followup.send(
                "I do not have permission to delete this channel.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.followup.send(
                "Failed to close this ticket due to an API error.",
                ephemeral=True,
            )

    @app_commands.command(name="ticket", description="Post the ticket panel in the configured channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def ticket_panel(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message(
                "This command can only be used in a server.",
                ephemeral=True,
            )
            return

        panel_channel = interaction.guild.get_channel(self.bot.ticket_channel_id)
        if not isinstance(panel_channel, discord.TextChannel):
            await interaction.response.send_message(
                "Configured ticket channel is invalid.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="POLICECLOUD - Ticket System",
            color=discord.Color.green(),
            description=(
                "Need help? Open a ticket by selecting the correct category below.\n"
                "Our team will assist you as quickly as possible.\n\n"
                "💰 **Buy**\n"
                "Purchase Minecraft server or VPS services\n\n"
                "📝 **Support**\n"
                "General help, technical issues, and server assistance\n\n"
                "🔧 **Renew**\n"
                "Renew your active server/service\n\n"
                "🎁 **Claim Reward**\n"
                "Claim giveaways, promos, or reward credits\n\n"
                "🤝 **Partnership**\n"
                "Business deals, collaborations, and partner requests\n\n"
                "Please provide clear details after opening your ticket to help us assist you faster."
            ),
            timestamp=datetime.now(UTC),
        )
        embed.set_footer(text="One open ticket per user • POLICECLOUD")

        try:
            await panel_channel.send(embed=embed, view=TicketPanelView(self))
        except discord.Forbidden:
            await interaction.response.send_message(
                "I do not have permission to send messages in the ticket panel channel.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "Failed to post the ticket panel. Please try again.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"Ticket panel posted in {panel_channel.mention}",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TicketCog(bot))
