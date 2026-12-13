"""Query extension."""

import asyncio
import re
from datetime import datetime
from io import BytesIO
from time import perf_counter
from typing import TYPE_CHECKING, Final, cast
from zoneinfo import ZoneInfo

import discord
import pytesseract
from discord import Interaction, app_commands
from discord.ext import commands, tasks
from discord.ext.commands import Cog, Context
from PIL import Image, ImageOps

from . import constants


if TYPE_CHECKING:  # pragma: no cover
    from . import CBot


__rules__: Final[dict[int, str]] = {
    1: "Be respectful to others. Being drunk is not an excuse for being stupid. Common-sense matters."
    " Just because it isn't explicitly written here, doesn't mean it doesn't break the rules.",
    2: "Please utilize the text and voice channels as they are described and keep things on topic."
    " Please be open to explaining and including others for any conversation you have here.",
    3: "Don't spam. Intentionally spamming gets you kicked or muted. Whether or not you are spamming is subject to"
    " interpretation of the moderator team. I will side with their judgment.",
    4: "Please do NOT use this as a venue for asking me when new videos will be released. "
    "I release stuff as fast as my schedule allows. See <#922613000047824956> for the breakdown",
    5: "In voice channels, please be courteous and do not hog the mic, scream, play background music, or "
    "other annoying things.",
    6: "Please no backseat gaming (we get enough of it on YouTube comments), and don't throw out spoilers to current"
    " things I or another person is working on.",
    7: "Feel free to use pictures in the chats, but nothing too crude, and nothing X rated. Insta-ban for anyone "
    "posting pornography, etc.",
    8: "Discord invites and promotions of your own content anywhere but <#298485559813210115> are restricted, "
    "if you wish to post one somewhere please check with Mods",
    9: "Please respect the Mods here. They are good people who sincerely want this environment to be awesome too. "
    "If they're advising you to change your behavior, it's the same as me doing it. Please listen.",
    10: "Some language will be deleted. I like the idea of maintaining a PG-13 community environment. "
    "Find a way to say it another way, if the bot kills your message.",
}
__source__ = "<https://github.com/Bluesy1/CharB0T/tree/main/charbot>"
_KEY_PERMISSIONS: Final[dict[int, str]] = {
    (1 << 1): "Kick Members",
    (1 << 2): "Ban Members",
    (1 << 3): "Administrator",
    (1 << 4): "Manage Channels",
    (1 << 5): "Manage Server",
    (1 << 7): "View Audit Log",
    (1 << 8): "Priority Speaker",
    (1 << 12): "Send TTS Messages",
    (1 << 13): "Manage Messages",
    (1 << 17): "Mention Everyone",
    (1 << 19): "View Guild Insights",
    (1 << 22): "Mute Members",
    (1 << 23): "Deafen Members",
    (1 << 24): "Move Members",
    (1 << 27): "Manage Nicknames",
    (1 << 28): "Manage Roles",
    (1 << 29): "Manage Webhooks",
    (1 << 30): "Manage Expressions",
    (1 << 33): "Manage Events",
    (1 << 34): "Manage Threads",
    (1 << 40): "Moderate (Timeout) Members",
    (1 << 43): "Create Expressions",
    (1 << 44): "Create Events",
    (1 << 51): "Pin Messages",
    (1 << 52): "Bypass Slowmode",
}


class Query(Cog):
    """Query cog.

    Parameters
    ----------
    bot : Bot
        The bot object to bind the cog to.

    Attributes
    ----------
    bot : Bot
        The bot object the cog is attached to.
    """

    def __init__(self, bot: "CBot"):
        self.ocr_done: set[int] = set()
        self.bot = bot

    async def cog_load(self) -> None:  # pragma: no cover
        """Load the cog."""
        self.ocr_done = self.bot.holder.get("ocr_done", self.ocr_done)
        self.clear_ocr_done.start()

    async def cog_unload(self) -> None:  # pragma: no cover
        """Unload the cog."""
        self.bot.holder["ocr_done"] = self.ocr_done
        self.clear_ocr_done.cancel()

    def cog_check(self, ctx: Context) -> bool:
        """Check to run for all cog commands.

        Parameters
        ----------
        ctx : Context
            The context of the command.

        Returns
        -------
        bool
            True if the user has the required permissions to use the cog.
        """
        if ctx.guild is None:
            return False
        author = ctx.author
        assert isinstance(author, discord.Member)  # skipcq: BAN-B101
        return all(role.id not in (684936661745795088, 676250179929636886) for role in author.roles) or any(
            role.id in (338173415527677954, 253752685357039617, 225413350874546176) for role in author.roles
        )

    @commands.command()
    async def time(self, ctx: Context):
        """Return eastern time.

        Parameters
        ----------
        ctx : Context
            The context of the command.
        """
        await ctx.reply(f"Charlie's time is: {datetime.now(ZoneInfo('America/Detroit')).strftime('%X %x %Z')}")

    @commands.command()
    @commands.cooldown(1, 300, commands.BucketType.channel)
    async def faq(self, ctx: commands.Context):
        """Return the FAQ.

        Parameters
        ----------
        ctx : Context
            The context of the command.
        """
        await ctx.reply(
            "**Frequently Asked Questions**\n\n"
            "**Read the FAQ and the following channels before asking questions:**\n"
            "**<#244635060144308224>, <#970138004947611710>, <#398949472840712192>, <#343806259319013378>**\n"
            "**Q:** What is the purpose of this bot?\n"
            "**A:** This bot is a tool for the Charlie's discord server. It is used to "
            "provide custom tools and communication for the server.\n\n"
            "**Q:** How do I use this bot?\n"
            "**A:** You can use the bot by using the prefix `!` and the command name, or slash commands. \n\n"
        )

    @commands.hybrid_command(name="source", description="Info about the source code")
    @app_commands.guilds(constants.GUILD_ID)
    @commands.cooldown(1, 60, commands.BucketType.channel)
    async def source(self, ctx: Context):
        """Return a reference to the source code for the bot and its license.

        References
        ----------
        Repository:
        https://github.com/Bluesy1/CharB0T/tree/main/charbot

        License:
        MIT - https://github.com/Bluesy1/CharB0T/blob/master/LICENSE

        Parameters
        ----------
        ctx: discord.ext.commands.Context
            The context of the command
        """
        await ctx.reply(f"{__source__}\nMIT License")

    @staticmethod
    def get_text(image: BytesIO) -> str:  # pragma: no cover
        """Get the text from an image using pytesseract"""
        img = Image.open(image)
        if getattr(img, "is_animated", False):
            img.seek(0)
            buf = BytesIO()
            img.save(buf, format="PNG", save_all=False)
            img = Image.open(buf)
        # pyrefly: ignore[no-matching-overload]
        unfiltered = re.sub(r"\n[\n ]*", "\n", pytesseract.image_to_string(ImageOps.grayscale(img)))
        return re.sub(r"", "", unfiltered, flags=re.IGNORECASE)

    @commands.command(aliases=["ocr"])
    @commands.max_concurrency(2, commands.BucketType.channel, wait=True)
    async def pull_text(self, ctx: Context, image: discord.Attachment | None = None):  # pragma: no cover
        """Pull the test out of an image using Optical Character Recognition.

        Parameters
        ----------
        ctx : Context
            The context of the command.
        image : discord.Attachment | None
            The image to pull text from.
        """
        try:
            langs = pytesseract.get_languages()
        except pytesseract.TesseractNotFoundError:
            await ctx.reply("Tesseract is not installed, I cannot read images.")
            __import__("logging").getLogger("charbot.query").error("Tesseract is not installed, I cannot read images.")
            return
        else:
            if "eng" not in langs:
                await ctx.reply("Tesseract does not have English installed, I cannot read images.")
                return

        async with ctx.typing():
            if image is None:
                if ref := ctx.message.reference:
                    if ref.message_id in self.ocr_done:
                        await ctx.reply("I have already read this image.")
                        return
                    self.ocr_done.add(cast(int, ref.message_id))
                    attachments = cast(discord.Message, ref.resolved).attachments
                    if len(attachments) == 1:
                        buffer = BytesIO(await attachments[0].read())
                        res = await asyncio.to_thread(self.get_text, buffer)
                    else:
                        await ctx.reply("Please provide an image or reply to a message with an image.")
                        return
                else:
                    await ctx.reply("Please provide an image or reply to a message with an image.")
                    return
            else:
                self.ocr_done.add(ctx.message.id)
                buffer = BytesIO(await image.read())
                res = await asyncio.to_thread(self.get_text, buffer)
            if len(res.strip()) < 5:
                await ctx.reply("I could not read any text from the image.")
            else:
                await ctx.reply(f"```\n{res.strip()[:300]}\n```")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):  # pragma: no cover
        """Called when a reaction is added to a message.

        Parameters
        ----------
        payload : discord.RawReactionActionEvent
            The payload of the reaction.
        """
        if (
            payload.guild_id != constants.GUILD_ID
            or (not payload.emoji.is_unicode_emoji() or payload.emoji.name != "\U0001f984")
            or payload.message_id in self.ocr_done
        ):
            return
        self.ocr_done.add(payload.message_id)
        guild = cast(discord.Guild, self.bot.get_guild(payload.guild_id))
        channel = cast(
            discord.TextChannel | discord.VoiceChannel,
            guild.get_channel(payload.channel_id) or await guild.fetch_channel(payload.channel_id),
        )
        message = await channel.fetch_message(payload.message_id)
        if len(message.attachments) < 1:
            await channel.send(f"Please only react to messages with at least one attachment. <@{payload.user_id}>")
            return
        buffer = BytesIO(await message.attachments[0].read())
        res = await asyncio.to_thread(self.get_text, buffer)
        if len(res.strip()) < 5:
            await channel.send(f"<@{payload.user_id}> I could not read any text from the image.")
        else:
            await channel.send(f"<@{payload.user_id}>\n```\n{res.strip()[:300]}\n```")

    @tasks.loop(hours=24)  # pragma: no cover
    async def clear_ocr_done(self):
        """Clear the OCR done set."""
        self.ocr_done.clear()

    @app_commands.command()
    @app_commands.guilds(constants.GUILD_ID)
    async def rules(
        self,
        interaction: Interaction["CBot"],
        rule: app_commands.Range[int, 1, 10] | None = None,
        member: discord.Member | None = None,
    ):
        """Get a rule or the rules of the server.

        Parameters
        ----------
        interaction: Interaction
            The interaction of the command.
        rule: app_commands.Range[int, 1, 10] | None
            The rule to get, if None, all rules are returned.
        member: discord.Member | None
            The member to get the rules for, if None, the author is quietly sent the rule(s).
        """
        resp = (
            f"**Rule {rule}** is {__rules__[rule]}\n The rules can be found here: <#1331317655482929154>"
            if rule
            else "\n".join(f"**{num}**: {_rule}" for num, _rule in __rules__.items())
        )

        if member:
            await interaction.response.send_message(
                f"{member.mention}:\n{resp}",
                allowed_mentions=discord.AllowedMentions(
                    users=[member], everyone=False, roles=False, replied_user=False
                ),
            )
        else:
            await interaction.response.send_message(resp, ephemeral=True)

    @staticmethod
    def _non_mod_cooldown(ctx: Context) -> commands.Cooldown | None:
        """Determines the cooldown for a user depending on their role.

        Parameters
        ----------
        ctx: Context
            The context of the command.
        """
        if ctx.guild is None:
            return commands.Cooldown(1, 600)
        try:
            member = cast(discord.Member, ctx.author)
            if any(member.get_role(role) for role in constants.MOD_ROLE_IDS):
                return None
            else:
                return commands.Cooldown(1, 300)
        except Exception:
            return commands.Cooldown(1, 300)

    @commands.hybrid_command(name="katie", aliases=("kaitlin",))
    @commands.dynamic_cooldown(_non_mod_cooldown, commands.BucketType.channel)
    @app_commands.guilds(constants.GUILD_ID)
    async def katie_info(self, ctx: Context):
        """Send a message about Katie's message patterns, to remind people if they are being disrespectful

        Parameters
        ----------
        ctx: Context
            The context of the command.
        """
        await ctx.reply(
            "When Kaitlin was a 3 month old child she died for about 5 minutes. "
            + "When she was brought back she had brain damage to the parts of her brain that deal with spelling and grammar, as well as her optical cortex. "
            + "While she's very smart, Katie is an auditory learner, meaning she learns better from audio formats and uses a screen reader (jaws for windows) on her PC."
        )

    @staticmethod
    async def _ping_check(ctx: commands.Context) -> bool:
        """Check to make sure runner is a moderator.

        Parameters
        ----------
        ctx : Context
            The context of the command.

        Returns
        -------
        bool
            True if the user is a moderator, False otherwise.

        Raises
        ------
        commands.CheckFailure
            If the user is not a moderator.
        """
        if ctx.guild is None:
            return False
        author = ctx.author
        assert isinstance(author, discord.Member)  # skipcq: BAN-B101
        return any(role.id in {338173415527677954, 253752685357039617, 225413350874546176} for role in author.roles)

    @commands.command()
    @commands.check(_ping_check)
    async def ping(self, ctx: commands.Context):
        """Ping Command TO Check Bot Is Alive.

        This command is used to check if the bot is alive.

        Parameters
        ----------
        self : Query
            The Query cog object.
        ctx : Context
            The context of the command.
        """
        start = perf_counter()
        await ctx.typing()
        end = perf_counter()
        typing = end - start
        start = perf_counter()
        await self.bot.pool.fetchrow("SELECT * FROM users WHERE id = $1", ctx.author.id)
        end = perf_counter()
        database = end - start
        start = perf_counter()
        message = await ctx.send("Ping ...")
        end = perf_counter()
        await message.edit(
            content=f"Pong!\n\nPing: {(end - start) * 1000:.2f}ms\nTyping: {typing * 1000:.2f}ms\nDatabase: "
            f"{database * 1000:.2f}ms\nWebsocket: {self.bot.latency * 1000:.2f}ms"
        )

    @commands.hybrid_command(name="sign")
    @app_commands.guilds(constants.GUILD_ID)
    async def sign_info(self, ctx: Context):
        """Send a message about BA sign design.

        Parameters
        ----------
        ctx: Context
            The context of the command.
        """
        msg = """\
**Looking to make a sign for Charlie's Big Ambitions businesses? Here's how it works:**

1. Pick a place that's made/named already in game, preferably one that's already final in name. 

2. Create an ad-banner, and a front-of-store-display image, jpg formatting. The measurements for the images must be exact, or they will not appear correctly in game. You can have your canvas be any size you want, but the final images submitted must be exactly the following sizes: 

For the front of store image, use
**1024 x 150**
For the square ad banner and logo, use
**1024 x 1024**

3. When you have some things that are cohesive and you're happy with, Send him a DM and let him know. Wait for a reply from him before uploading the images (helps prevent things being flagged as spam).

*Standard disclaimer: Charlie does not promise to use any/every image submitted. By submitting any image you agree that you are the original creator of the image, that no AI was used in the creation of the image, and agree to grant Charlie a non-exclusive, worldwide commercial license to use this image in his YouTube videos in perpetuity. Charlie will only use them for his own videos on his own channel, and will not show them or use them for any other purpose.*"""
        if ctx.interaction:
            await ctx.interaction.response.send_message(msg, ephemeral=True)
        else:
            try:
                await ctx.author.send(msg)
            except discord.Forbidden:
                await ctx.reply(msg)

    @commands.hybrid_command(name="whois", hidden=True)
    @app_commands.guilds(constants.GUILD_ID)
    @app_commands.default_permissions(moderate_members=True)
    async def whois(self, ctx: Context, member: discord.Member | discord.User):
        """Send a message about a member's information.

        Parameters
        ----------
        ctx: Context
            The context of the command.
        member: discord.Member
            The member to get information about.
        """
        if not isinstance(member, discord.Member):
            await ctx.reply(
                f"{member.name} (`{member.id}`) is not a member of this server. (Account created: {discord.utils.format_dt(member.created_at, 'F')})"
            )
            return
        roles = " ".join(role.mention for role in reversed(member.roles) if role.name != "@everyone") or "None"
        if len(roles) > 1024:
            roles = roles[:1021] + "..."
        key_perms = (
            ", ".join(perm for bit, perm in _KEY_PERMISSIONS.items() if member.guild_permissions.value & bit) or "None"
        )
        if len(key_perms) > 1024:
            key_perms = key_perms[:1021] + "..."
        if member.id == member.guild.owner_id:
            ack = "Server Owner"
        elif member.guild_permissions.administrator:
            ack = "Server Admin"
        elif member.guild_permissions & discord.Permissions.elevated():
            ack = "Server Moderator"
        else:
            ack = None
        embed = (
            discord.Embed(
                description=member.mention,
                color=next(
                    (role.color for role in reversed(member.roles) if role.color.value != 0), discord.Color.default()
                ),
                timestamp=discord.utils.utcnow(),
            )
            .set_author(name=member.name, icon_url=member.display_avatar.url)
            .set_thumbnail(url=member.display_avatar.url)
            .set_footer(text=f"ID: {member.id}")
            .add_field(
                name="Joined",
                value=discord.utils.format_dt(member.joined_at, "F") if member.joined_at else "Unknown",
                inline=True,
            )
            .add_field(
                name="Created",
                value=discord.utils.format_dt(member.created_at, "F") if member.created_at else "Unknown",
                inline=True,
            )
            .add_field(name=f"Roles[{len(member.roles) - 1}]", value=roles, inline=False)
            .add_field(name="Key Permissions", value=key_perms, inline=False)
        )
        if ack:
            embed.add_field(name="Acknowledgements", value=ack, inline=True)
        await ctx.reply(embed=embed)


async def setup(bot: "CBot"):  # pragma: no cover
    """Load Plugin.

    Parameters
    ----------
    bot : commands.Bot
        The bot object to bind the cog to.
    """
    await bot.add_cog(Query(bot), override=True)
