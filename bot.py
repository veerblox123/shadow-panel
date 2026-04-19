import asyncio
import logging
import os

import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv


logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ticket-bot")


def get_env_int(name: str) -> int:
    """Read an integer env var and raise a clear error if missing/invalid."""
    value = os.getenv(name)
    if value is None:
        raise ValueError(f"Missing required environment variable: {name}")
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer.") from exc


def get_optional_env_int_list(name: str) -> list[int]:
    """Read comma-separated integer IDs from env. Empty value => empty list."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return []

    result: list[int] = []
    for chunk in raw.split(","):
        item = chunk.strip()
        if not item:
            continue
        try:
            result.append(int(item))
        except ValueError as exc:
            raise ValueError(f"Environment variable {name} must contain comma-separated integers.") from exc
    return result


class TicketBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True

        super().__init__(command_prefix="!", intents=intents)

        # Load required config values from environment.
        self.guild_id = get_env_int("GUILD_ID")
        self.ticket_channel_id = get_env_int("TICKET_CHANNEL_ID")
        self.category_id = get_env_int("CATEGORY_ID")
        self.staff_role_id = get_env_int("STAFF_ROLE_ID")

        # Optional higher-up roles that keep speaking access after claim.
        self.higher_up_role_ids = get_optional_env_int_list("HIGHER_UP_ROLE_IDS")

        # Optional transcript destination channel.
        transcript_channel_raw = os.getenv("TRANSCRIPT_CHANNEL_ID", "").strip()
        self.transcript_channel_id = int(transcript_channel_raw) if transcript_channel_raw else None

    async def setup_hook(self) -> None:
        # Load cog(s) and sync slash commands to a single guild for instant updates.
        await self.load_extension("cogs.tickets")
        guild = discord.Object(id=self.guild_id)
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        logger.info("Synced %s app command(s) to guild %s", len(synced), self.guild_id)

    async def _update_ticket_presence(self) -> None:
        guild = self.get_guild(self.guild_id)
        ticket_count = 0

        if guild is not None:
            category = guild.get_channel(self.category_id)
            if isinstance(category, discord.CategoryChannel):
                ticket_count = len(category.text_channels)

        activity = discord.Activity(
            type=discord.ActivityType.watching,
            name=f"{ticket_count} tickets",
        )
        await self.change_presence(activity=activity)

    @tasks.loop(seconds=30)
    async def presence_task(self) -> None:
        await self._update_ticket_presence()

    @presence_task.before_loop
    async def before_presence_task(self) -> None:
        await self.wait_until_ready()

    async def on_ready(self) -> None:
        logger.info("Logged in as %s (%s)", self.user, self.user.id if self.user else "unknown")

        # First show your custom credit status.
        await self.change_presence(activity=discord.CustomActivity(name="Made with love by @hahahaimapro"))
        await asyncio.sleep(5)

        # Then switch to watching ticket count and keep it updated.
        await self._update_ticket_presence()
        if not self.presence_task.is_running():
            self.presence_task.start()

    async def on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: discord.app_commands.AppCommandError,
    ) -> None:
        logger.exception("App command error: %s", error)

        message = "An unexpected error occurred. Please try again or contact staff."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


def main() -> None:
    load_dotenv()

    token = os.getenv("BOT_TOKEN")
    if not token:
        raise ValueError("Missing required environment variable: BOT_TOKEN")

    bot = TicketBot()
    bot.run(token)


if __name__ == "__main__":
    main()
