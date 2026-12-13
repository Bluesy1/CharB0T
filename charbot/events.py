"""Event handling for Charbot."""
# cspell: ignore modmail

import difflib
import logging
import re
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING, cast

import discord
from discord import Color, ui
from discord.ext import tasks
from discord.ext.commands import Cog
from discord.utils import format_dt, utcnow
from urlextract import URLExtract

from . import CBot, constants


if TYPE_CHECKING:  # pragma: no cover
    from .levels import Leveling


CONTENT_PLANS_CURRENT_PLANS = 922616414781714442
CONTENT_PLANS_FUTURE_PLANS = 941908627399258162
NOSY_ALLOWED_MENTIONS = discord.AllowedMentions(roles=[discord.Object(constants.NOSY_ROLE)])
_LOGGER = logging.getLogger(__name__)


class UnTimeoutView(ui.LayoutView):
    def __init__(self, member: discord.Member, at: datetime | None = None) -> None:
        super().__init__()
        self.add_item(
            ui.Container(
                ui.TextDisplay(f"## [UNTIMEOUT] {member}"),  # cspell: disable-line
                ui.TextDisplay(f"**User**:\t{member.mention}\n**Ended**:\t{format_dt(at or utcnow())}"),
                ui.Separator(),
                ui.TextDisplay(f"-# {member.id}"),
                accent_color=Color.green(),
            )
        )


class MuteView(ui.LayoutView):
    def __init__(self, message: discord.Message, reason: str) -> None:
        super().__init__()
        self.add_item(
            ui.Container(
                ui.TextDisplay(f"## Mute: {reason} by non mod"),
                ui.TextDisplay(f"```md\n{message.content[:3900]}\n```"),
                ui.Separator(),
                ui.TextDisplay(f"-# Sent by {message.author.display_name}-{message.author.id}"),
                accent_color=Color.red(),
            )
        )


def time_string_from_seconds(delta: float) -> str:
    """Convert seconds to a string.

    Parameters
    ----------
    delta : float
        The number of seconds to convert to a string

    Returns
    -------
    delta: str
        The delta as a string
    """
    minutes, sec = divmod(delta, 60)
    hour, minutes = divmod(minutes, 60)
    day, hour = divmod(hour, 24)
    year, day = divmod(day, 365)
    return f"{year} Year(s), {day} Day(s), {hour} Hour(s), {minutes} Min(s), {sec:.2f} Sec(s)"


def url_posting_allowed(
    channel: discord.TextChannel | discord.VoiceChannel | discord.Thread, roles: list[discord.Role]
) -> bool:
    """Check if the combination of roles and channel allows for links to be posted.

    Parameters
    ----------
    channel: discord.TextChannel | discord.VoiceChannel | discord.Thread
        The channel the message was posted in
    roles: list[discord.Role]
        The roles the user has

    Returns
    -------
    allowed: bool
        Whether or not the combination is allowed
    """
    if (
        isinstance(channel, discord.Thread)
        and channel.parent_id == constants.GAMES_FORUM_ID
        and (
            any(tag.id == constants.GAME_SUGGESTIONS_TAG_ID for tag in channel.applied_tags)
            or channel.message_count < 2
            or channel.id == channel.last_message_id
            or channel.id == getattr(channel.starter_message, "id", None)
        )
    ):
        # if the parent is this, then the channel is the games channel and if the channel has the
        # suggestions tag, then it's a game thread, and we want to allow urls in it
        # OR the message is the starter message for a thread in the channel, and we want to allow it
        return True
    if isinstance(channel, discord.Thread) and channel.parent_id == 1497045860301934714:
        # if the parent is this, then this thread is a character request thread, and we want to allow files/images in it
        return True
    if channel.category_id in constants.SPECIAL_CATEGORIES:
        # if the channel is in an admin or info category, we want to allow urls
        return True
    if channel.id in constants.LINK_ALLOWED_CHANNELS:
        # the channel is allowed to have links, but they may not embed
        return True
    # If so far the url hasn't been allowed, test if the author has a role that allows it
    return any(role.id in constants.LINK_ALLOWED_ROLES for role in roles)


_EMOJI_RE = re.compile(r"<a?:(\w+):\d{17,19}>")
_CHANNEL_MENTION_RE = re.compile(r"<#\d{17,20}>")
_EXTRA_LINES_RE = re.compile(r"@@.+?@@\n")


def clean_diff(text: str, /) -> str:
    """Clean a diff text for display.

    Parameters
    ----------
    text : str
        The diff text to clean.
    Returns
    -------
    str
        The cleaned diff text.
    """
    text = _EMOJI_RE.sub(r":\1:", text)
    text = text.replace("<#377852839189282827>", "#schedule")
    text = _CHANNEL_MENTION_RE.sub("#unknown", text)  # Temporary replacement
    text = _EXTRA_LINES_RE.sub("", text)

    return text


def limit_string_length(string: str, max_length: int) -> str:
    """Limit the length of a string to a maximum length.

    Parameters
    ----------
    string : str
        The string to limit.
    max_length : int
        The maximum length of the string.

    Returns
    -------
    str
        The limited string.
    """
    if len(string) > max_length:
        return string[: max_length - 3] + "..."
    return string


class Events(Cog):
    """Event Cog.

    This cog handles all events that occur in the server.

    Parameters
    ----------
    bot : CBot
        The bot instance.

    Attributes
    ----------
    bot : CBot
        The bot instance.
    """

    __slots__ = (
        "bot",
        "timeouts",
        "members",
        "webhook",
        "tilde_regex",
        "extractor",
    )

    def __init__(self, bot: CBot):
        self.bot = bot
        self.timeouts: dict[int, datetime] = {}
        self.members: dict[int, datetime] = {}
        self.tilde_regex = re.compile(
            r"~~:\.\|:;~~|tilde tilde colon dot vertical bar colon semicolon tilde tilde", re.MULTILINE | re.IGNORECASE
        )
        self.extractor = URLExtract()

    async def cog_load(self) -> None:  # pragma: no cover
        """Cog load function.

        This is called when the cog is loaded, and initializes the
        log_un-timeout task and the members cache
        """
        self.timeout_webhook = await self.bot.fetch_webhook(945514428047167578)
        self.ban_webhook = await self.bot.fetch_webhook(1496177828331258036)
        self.nosy_webhook = await self.bot.fetch_webhook(1464810032020324500)
        self.automated_logging_webhook = await self.bot.fetch_webhook(1525548902273515680)
        self.log_untimeout.start()
        guild = self.bot.get_guild(constants.GUILD_ID) or await self.bot.fetch_guild(constants.GUILD_ID)
        self.update_channel = cast(
            discord.TextChannel,
            guild.get_channel(constants.CONTENT_PLANS) or await guild.fetch_channel(constants.CONTENT_PLANS),
        )
        self.current_message = (
            self.bot.holder.pop("content_plans_current_message_content", None)
            or (await self.update_channel.fetch_message(CONTENT_PLANS_CURRENT_PLANS)).content
        )
        self.future_message = (
            self.bot.holder.pop("content_plans_future_message_content", None)
            or (await self.update_channel.fetch_message(CONTENT_PLANS_FUTURE_PLANS)).content
        )
        self.members.update(
            {user.id: user.joined_at async for user in guild.fetch_members(limit=None) if user.joined_at is not None}
        )
        self.notify_updated_content_plans.start()

    async def cog_unload(self) -> None:  # skipcq: PYL-W0236  # pragma: no cover
        """Call when cog is unloaded.

        This stops the log_untimeout task
        """
        self.log_untimeout.cancel()
        self.notify_updated_content_plans.cancel()
        self.bot.holder["content_plans_current_message_content"] = self.current_message
        self.bot.holder["content_plans_future_message_content"] = self.future_message

    async def parse_timeout(self, after: discord.Member, *, rejoin: bool = False) -> None:
        """Parse the timeout and logs it to the mod log.

        Parameters
        ----------
        after : discord.Member
            The member after the update
        rejoin : bool, optional
            Whether the member rejoined while timed out, by default False
        """
        until = cast(datetime, after.timed_out_until)
        time_delta = until + timedelta(seconds=1) - utcnow()
        time_string = ""
        if time_delta.days // 7 != 0:  # pragma: no branch
            time_string += f"{time_delta.days // 7} Week{'s' if time_delta.days // 7 > 1 else ''}"
        if time_delta.days % 7 != 0:  # pragma: no branch
            time_string += f"{', ' if bool(time_string) else ''}{time_delta.days % 7} Day(s) "
        if time_delta.seconds // 3600 > 0:  # pragma: no branch
            time_string += f"{', ' if bool(time_string) else ''}{time_delta.seconds // 3600} Hour(s) "
        if (time_delta.seconds % 3600) // 60 != 0:  # pragma: no branch
            time_string += f"{', ' if bool(time_string) else ''}{(time_delta.seconds % 3600) // 60} Minute(s) "
        if (time_delta.seconds % 3600) % 60 != 0:  # pragma: no branch
            time_string += f"{', ' if bool(time_string) else ''}{(time_delta.seconds % 3600) % 60} Second(s) "
        view = ui.LayoutView()
        view.add_item(
            ui.Container(
                ui.TextDisplay(f"## [TIMEOUT] {after}{' **Rejoin**' if rejoin else ''}"),
                ui.TextDisplay(
                    f"**User**:\t{after.mention}\n**Duration**:\t{time_string}\n**Until**:\t{format_dt(until)}"
                ),
                ui.Separator(),
                ui.TextDisplay(f"-# {after.id}"),
                accent_color=Color.red(),
            )
        )
        bot = self.bot.user
        await self.timeout_webhook.send(view=view, username=bot.name, avatar_url=bot.display_avatar.url)
        self.timeouts.update({after.id: until})

    @tasks.loop(seconds=30)
    async def log_untimeout(self) -> None:  # pragma: no cover
        """Un-timeout Report Task.

        This task runs every 30 seconds and checks if any users that have been timed out have had their timeouts
        expired. If they have, it will send a message to the mod channel.
        """
        removable = []
        for i, j in self.timeouts.copy().items():
            if j < datetime.now(tz=UTC):
                guild = self.bot.get_guild(constants.GUILD_ID)
                if guild is None:
                    guild = await self.bot.fetch_guild(constants.GUILD_ID)
                try:
                    member = await guild.fetch_member(i)
                except discord.NotFound:
                    removable.append(i)
                    continue
                if not member.is_timed_out():
                    bot = self.bot.user
                    await self.timeout_webhook.send(
                        view=UnTimeoutView(member, j), username=bot.name, avatar_url=bot.display_avatar.url
                    )
                    removable.append(i)
                elif member.is_timed_out():
                    self.timeouts.update({i: cast(datetime, member.timed_out_until)})
        for i in removable:
            self.timeouts.pop(i)

    @Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        """Process when a member joins the server and adds them to the members cache.

        Parameters
        ----------
        member : discord.Member
            The member that joined the server
        """
        if member.guild.id == constants.GUILD_ID:  # pragma: no branch
            self.members.update({member.id: utcnow()})
            if member.is_timed_out():
                await self.parse_timeout(member, rejoin=True)

    @Cog.listener()
    async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) -> None:  # pragma: no cover
        """Process when a member leaves the server and removes them from the members cache.

        Parameters
        ----------
        payload : discord.RawMemberRemoveEvent
            The payload of the member leaving the server
        """
        if payload.guild_id == constants.GUILD_ID:
            user = payload.user
            self.timeouts.pop(user.id, None)
            if isinstance(user, discord.Member):
                _time = self.members.pop(user.id, user.joined_at) or utcnow() - timedelta(hours=1)
                time_string = time_string_from_seconds(abs(utcnow() - _time).total_seconds())
            elif isinstance(user, discord.User) and user.id in self.members:
                time_string = time_string_from_seconds(
                    abs(utcnow() - self.members.pop(user.id, utcnow() - timedelta(hours=1))).total_seconds()
                )
            else:
                time_string = "Unknown"
            channel = cast(
                discord.TextChannel,
                self.bot.get_channel(430197357100138497) or await self.bot.fetch_channel(430197357100138497),
            )
            await channel.send(f"**{user}** has left the server. ID:{user.id}. Time on Server: {time_string}")
            await self.bot.pool.execute("UPDATE levels SET xp=LEAST(20, xp) WHERE id=$1", user.id)

    async def _do_check_honeypot(self, before: discord.Member, after: discord.Member) -> bool:
        whitelisted = any(after.get_role(role_id) for role_id in constants.HONEYPOT_EXCLUDED_ROLE_IDS)
        assert after.joined_at is not None
        action_taken = False
        if all(after.get_role(role_id) for role_id in constants.HONEYPOT_ROLES_IDS) and not whitelisted:
            action_taken = True
            view = ui.LayoutView()
            view.add_item(
                ui.Container(
                    ui.TextDisplay(f"## [BAN] {after} picked up the honeypot role"),
                    ui.TextDisplay(
                        f"**User**:\t{after.mention} ({after.name})\nBanned: Picked up honeypot role & all self assignable roles."
                    ),
                    ui.TextDisplay(f"Roles [{len(after.roles)}]: {', '.join(role.name for role in after.roles)}"),
                    ui.TextDisplay(
                        f"**Joined**:\t{format_dt(after.joined_at)}\n **Account Created**:\t{format_dt(after.created_at)}"
                    ),
                    ui.Separator(),
                    ui.TextDisplay(f"-# {after.id} • {format_dt(utcnow())}"),
                    accent_color=Color.dark_red(),
                )
            )
            bot = self.bot.user
            banned = False
            try:
                await after.ban(reason="Picked up honeypot role", delete_message_days=0)
            except discord.HTTPException:
                _LOGGER.exception("Failed to ban user %s for picking up honeypot role.", after)
            else:
                banned = True
            finally:
                await self.ban_webhook.send(
                    view=view,
                    username=bot.name,
                    avatar_url=bot.display_avatar.url,
                    allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
                )
                if not banned:
                    await self.ban_webhook.send("<@&1362428821789479072>: Failed to ban user.")
        elif after.get_role(constants.HONEYPOT_ROLE_ID) and not before.get_role(constants.HONEYPOT_ROLE_ID):
            action_taken = True
            do_timeout = not whitelisted
            view = ui.LayoutView()
            view.add_item(
                ui.Container(
                    ui.TextDisplay(f"## [{'TIMEOUT' if do_timeout else 'ALERT'}] {after} picked up the honeypot role"),
                    ui.TextDisplay(f"**User**:\t{after.mention} ({after.name})\nAlert: Picked up honeypot role."),
                    ui.TextDisplay(f"Roles [{len(after.roles)}]: {', '.join(role.name for role in after.roles)}"),
                    ui.TextDisplay(
                        f"**Joined**:\t{format_dt(after.joined_at)}\n **Account Created**:\t{format_dt(after.created_at)}"
                    ),
                    ui.Separator(),
                    ui.TextDisplay(f"-# {after.id} • {format_dt(utcnow())}"),
                    accent_color=Color.orange(),
                )
            )
            bot = self.bot.user
            if do_timeout:
                success = False
                try:
                    await after.timeout(timedelta(days=1), reason="Picked up honeypot role")
                except discord.HTTPException:
                    _LOGGER.exception("Failed to timeout user %s for picking up honeypot role.", after)
                else:
                    success = True
                finally:
                    await self.timeout_webhook.send(
                        view=view,
                        username=bot.name,
                        avatar_url=bot.display_avatar.url,
                        allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
                    )
                    if not success:
                        await self.timeout_webhook.send("<@&1362428821789479072>: Failed to timeout user.")

        return action_taken

    @Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """Process when a member is timed out or untimed out.

        If the member is timed out, it adds them to the timeouts cache
        If the member is untimed out, it removes them from the timeouts cache
        In both cases, it logs the action to the mod log
        If a member picked up the honeypot role, they are banned immediately, and the action is logged to the mod log.

        Parameters
        ----------
        before : discord.Member
            The member before the update
        after : discord.Member
            The member after the update
        """
        if after.guild.id != constants.GUILD_ID:
            return
        if before.nick != after.nick:
            embed = (
                discord.Embed(
                    color=3375061,
                    description=f"**{after.mention} nickname changed**",
                    timestamp=utcnow(),
                )
                .add_field(name="Before", value=f"{before.nick or before.name}", inline=False)
                .add_field(name="After", value=f"{after.nick or after.name}", inline=False)
                .set_author(name=after.display_name, icon_url=after.display_avatar.url)
                .set_footer(text=f"ID: {after.id}")
            )
            await self.automated_logging_webhook.send(embed=embed)
        bot = self.bot.user
        if before.roles != after.roles:  # noqa: SIM102
            if await self._do_check_honeypot(before, after):  # If we took action, break out of event.
                return
        try:  # pragma: no cover
            if after.timed_out_until != before.timed_out_until:
                if after.is_timed_out():
                    await self.parse_timeout(after)
                else:
                    await self.timeout_webhook.send(
                        view=UnTimeoutView(after), username=bot.name, avatar_url=bot.display_avatar.url
                    )
                    self.timeouts.pop(after.id, None)
        except Exception:  # skipcq: PYL-W0703  # pragma: no cover
            if after.is_timed_out():
                await self.parse_timeout(after)

    @Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        """Log when a member is banned.

        Parameters
        ----------
        guild : discord.Guild
            The guild where the ban occurred
        user : discord.User
            The user that was banned
        """
        if guild.id != constants.GUILD_ID:
            return

        embed = (
            discord.Embed(
                color=16729871,
                description=f"{user.mention} {user.name}",
                timestamp=utcnow(),
            )
            .set_author(name="Member Banned", icon_url=user.display_avatar.url)
            .set_footer(text=f"ID: {user.id}")
            .set_thumbnail(url=user.display_avatar.url)
        )
        await self.automated_logging_webhook.send(embed=embed)

    @Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        """Log when a member is unbanned.

        Parameters
        ----------
        guild : discord.Guild
            The guild where the unban occurred
        user : discord.User
            The user that was unbanned
        """
        if guild.id != constants.GUILD_ID:
            return

        embed = (
            discord.Embed(
                color=3375061,
                description=f"{user.mention} {user.name}",
                timestamp=utcnow(),
            )
            .set_author(name="Member Unbanned", icon_url=user.display_avatar.url)
            .set_footer(text=f"ID: {user.id}")
            .set_thumbnail(url=user.display_avatar.url)
        )
        await self.automated_logging_webhook.send(embed=embed)

    @Cog.listener()
    async def on_thread_create(self, thread: discord.Thread) -> None:
        """When a thread (post) is created in a forum channel, pin it.

        Parameters
        ----------
        thread : discord.Thread
            The thread that was created
        """
        if not isinstance(thread.parent, discord.ForumChannel):  # pragma: no cover
            return

        message = thread.get_partial_message(thread.id)
        try:
            await message.pin()
            msg = await message.fetch()
            if (
                thread.parent_id == constants.GAMES_FORUM_ID
                and any(tag.id == constants.GAME_SUGGESTIONS_TAG_ID for tag in thread.applied_tags)
                and not self.extractor.has_urls(msg.content)
            ):  # pragma: no cover
                # If the parent is this, then the channel is the games channel and if the thread has the
                #  suggestions tag, then it's a game thread, and if it doesn't have a url in the first message
                #  we want to remind them to add one
                await thread.send(
                    f"Hi <@{msg.author.id}>, thanks for your suggestion, unfortunately, "
                    "it appears you didn't add a link to a game suggestion! "
                    "Please edit your initial post to include a link, or send a new message with a link, thanks!"
                    "\n*This is an automated message, please ignore if it was sent in error.*"
                )
        except discord.HTTPException:  # pragma: no cover
            # We don't care about the exception, we just don't want this error to propagate, because it can be caused
            # by a known race condition between on_thread_create and message_create, depending on which gets sent first
            # by the gateway.
            pass

    @Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ):
        """Log when a member joins or leaves a voice channel.

        Parameters
        ----------
        member : discord.Member
            The member that joined or left the voice channel
        before : discord.VoiceState
            The voice state before the update
        after : discord.VoiceState
            The voice state after the update
        """
        if after.channel is not None and before.channel is None:  # Joined a voice channel
            embed = (
                discord.Embed(
                    color=4437377,
                    description=f"**{member.mention} joined voice channel {after.channel.mention}**",
                    timestamp=utcnow(),
                )
                .set_author(name=member.display_name, icon_url=member.display_avatar.url)
                .set_footer(text=f"ID: {member.id}")
            )
            await self.automated_logging_webhook.send(embed=embed)
        elif after.channel is None and before.channel is not None:  # Left a voice channel
            embed = (
                discord.Embed(
                    color=16729871,
                    description=f"**{member.mention} left voice channel {before.channel.mention}**",
                    timestamp=utcnow(),
                )
                .set_author(name=member.display_name, icon_url=member.display_avatar.url)
                .set_footer(text=f"ID: {member.id}")
            )
            await self.automated_logging_webhook.send(embed=embed)
        elif before.channel is not None and after.channel is not None:  # Switched voice channels
            if before.channel.id == after.channel.id:
                return  # No change in channel, ignore
            embed = (
                discord.Embed(
                    color=4437377,
                    description=f"**{member.mention} switched voice channels {before.channel.mention} -> {after.channel.mention}**",
                    timestamp=utcnow(),
                )
                .set_author(name=member.display_name, icon_url=member.display_avatar.url)
                .set_footer(text=f"ID: {member.id}")
            )
            await self.automated_logging_webhook.send(embed=embed)

    async def _scan_message(self, message: discord.Message, is_edit: bool = False) -> None:
        assert message.guild is not None
        author = cast(discord.Member, message.author)
        IS_NOT_MOD = all(role.id not in constants.EVERYONE_PING_ALLOWED_ROLES for role in author.roles)
        if any(item in message.content for item in [f"<@&{message.guild.id}>", "@everyone", "@here"]) and IS_NOT_MOD:
            try:
                await message.delete()
            finally:
                await author.add_roles(
                    discord.Object(id=676250179929636886),
                    discord.Object(id=684936661745795088),
                )
                view = MuteView(message, "Everyone/Here Ping")
                bot = self.bot.user
                await self.timeout_webhook.send(view=view, username=bot.name, avatar_url=bot.display_avatar.url)
            return  # skipcq: PYL-W0150
        if self.tilde_regex.search(message.content):  # pragma: no cover
            await message.delete()
            return
        # pyrefly: ignore[bad-assignment]
        urls: frozenset[str] = frozenset(self.extractor.gen_urls(message.content))  # pyright: ignore[reportAssignmentType]
        if any("t.me" in url or "telegram.me" in url for url in urls) and IS_NOT_MOD:
            try:
                await message.delete()
            finally:
                await author.add_roles(
                    discord.Object(id=676250179929636886),
                    discord.Object(id=684936661745795088),
                )
                view = MuteView(message, "Telegram link sent")
                bot = self.bot.user
                await self.timeout_webhook.send(view=view, username=bot.name, avatar_url=bot.display_avatar.url)
            return  # skipcq: PYL-W0150
        if any("discord.com/channels/225345178955808768" not in url for url in urls) and not url_posting_allowed(
            cast(discord.TextChannel | discord.VoiceChannel | discord.Thread, message.channel), author.roles
        ):
            try:
                # if the url still isn't allowed, delete the message
                await message.delete()
            except discord.HTTPException:
                pass
            try:
                await message.author.send(f"You need to be at least level 2 to post links in {message.guild.name}!")
            except discord.HTTPException:
                pass
            return
        if is_edit:
            return
        # at this point, all checks for bad messages have passed, and we can let the levels cog assess XP gain
        levels_cog = cast("Leveling | None", self.bot.get_cog("Leveling"))  # pragma: no cover
        if levels_cog is not None:  # pragma: no cover
            await levels_cog.proc_xp(message)

    @Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """Listen for messages sent that the bot can see.

        If the message is sent by a non-mod user, it will check for a disallowed ping
        and will delete the message if it is found, and log it.
        Scans guild messages for prohibited content
        If the message is a dm, it logs it in the dm_logs channel and redirects them to the new mod support method.

        Parameters
        ----------
        message : discord.Message
            The message sent to the websocket from discord.
        """
        if message.content is None or message.author.bot:
            return
        if message.guild is None:
            channel = cast(
                discord.TextChannel,
                self.bot.get_channel(906578081496584242) or await self.bot.fetch_channel(906578081496584242),
            )
            mentions = discord.AllowedMentions.none()
            await channel.send(message.author.mention, allowed_mentions=mentions)
            view = ui.LayoutView()
            if message.content:
                view.add_item(ui.Container(ui.TextDisplay(f"```md\n{message.content[:3900]}\n```")))
            else:  # pragma: no cover
                view.add_item(ui.Container(ui.TextDisplay(f"Message Contained no text Content:```\n{message!r}\n```")))
            await channel.send(view=view, allowed_mentions=mentions)
            # await message.channel.send(
            #     "Hi! If this was an attempt to reach the mod team through modmail,"
            #     " that has been removed, in favor of "
            #     "mod support, which you can find in <#398949472840712192>"
            # )
            return
        await self._scan_message(message)

    @Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        """Log when a message is edited.

        Parameters
        ----------
        before : discord.Message
            The message before the edit
        after : discord.Message
            The message after the edit
        """
        if before.content == after.content or before.author.bot:
            return
        if after.guild is None:
            return
        member = cast(discord.Member, after.author)
        channel = cast(discord.TextChannel, after.channel)

        if channel.category_id in constants.SPECIAL_CATEGORIES and channel.id not in {
            398949472840712192,
            244094903792041985,
        }:  # faq-and-support & vip-lounge channels
            return

        embed = (
            discord.Embed(
                color=3375061,
                description=f"**Message edited in {channel.mention}** [Jump to message]({after.jump_url})",
                timestamp=utcnow(),
            )
            .add_field(name="Before", value=f"{limit_string_length(before.content, 1024)}", inline=False)
            .add_field(name="After", value=f"{limit_string_length(after.content, 1024)}", inline=False)
            .set_author(name=member.display_name, icon_url=member.display_avatar.url)
            .set_footer(text=f"User ID: {member.id}")
        )
        await self.automated_logging_webhook.send(embed=embed)
        await self._scan_message(after, is_edit=True)  # Process the edited message for disallowed content

    @Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        """Log when a message is deleted.

        Parameters
        ----------
        message : discord.Message
            The message that was deleted
        """
        if message.author.bot or message.guild is None:
            return
        member = cast(discord.Member, message.author)
        channel = cast(discord.TextChannel, message.channel)

        if channel.category_id in constants.SPECIAL_CATEGORIES and channel.id not in {
            398949472840712192,
            244094903792041985,
        }:  # faq-and-support & vip-lounge channels
            return

        embed = (
            discord.Embed(
                color=16729871,
                description=f"**Message sent by {member.display_name} deleted in {channel.mention}**",
                timestamp=utcnow(),
            )
            .add_field(name="Content", value=f"{limit_string_length(message.content, 1024)}", inline=False)
            .set_author(name=member.display_name, icon_url=member.display_avatar.url)
            .set_footer(text=f"Author: {member.id} | Message ID: {message.id}")
        )
        await self.automated_logging_webhook.send(embed=embed)

    @Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        """Log when multiple messages are deleted at once.

        Parameters
        ----------
        payload : discord.RawBulkMessageDeleteEvent
            The payload of the bulk message delete event
        """
        if not payload.guild_id:
            return
        guild = self.bot.get_guild(payload.guild_id) or await self.bot.fetch_guild(payload.guild_id)
        channel = cast(
            discord.TextChannel,
            guild.get_channel(payload.channel_id) or await guild.fetch_channel(payload.channel_id),
        )
        embed = discord.Embed(
            color=3375061,
            description=f"**Bulk Delete in {channel.mention}**, {len(payload.message_ids)} messages deleted.",
            timestamp=utcnow(),
        ).set_author(name=guild.name, icon_url=guild.icon.url if guild.icon else None)
        await self.automated_logging_webhook.send(embed=embed)

    @tasks.loop(
        time=[time(14), time(17), time(20), time(1), time(4)],  # UTC times for 9am, 12pm, 3pm, 8pm, and 11pm Eastern
    )
    async def notify_updated_content_plans(self) -> None:
        """Notify about updated content plans if there are any changes."""
        current_message = await self.update_channel.fetch_message(CONTENT_PLANS_CURRENT_PLANS)
        future_message = await self.update_channel.fetch_message(CONTENT_PLANS_FUTURE_PLANS)
        bot = self.bot.user
        # cspell: ignore tofile lineterm
        notification_sent = False
        if current_message.content != self.current_message:
            edited_at = cast(datetime, current_message.edited_at)
            diff = difflib.unified_diff(
                self.current_message.splitlines(),
                current_message.content.splitlines(),
                fromfile="Previous Plans",
                tofile="Updated Plans",
                lineterm="",
            )
            diff_text = clean_diff("\n".join(diff))
            view = ui.LayoutView()
            view.add_item(
                ui.Container(
                    ui.TextDisplay("## Current Plans Updated"),
                    ui.TextDisplay(f"```diff\n{diff_text[:3900]}\n```"),
                    ui.Separator(),
                    ui.TextDisplay(f"-# Updated at {format_dt(edited_at)}"),
                    accent_color=Color.blue(),
                )
            )
            try:
                m = await self.nosy_webhook.send(view=view, avatar_url=bot.display_avatar.url, wait=True)
            except discord.DiscordServerError as e:  # Discord server error, log and skip
                _LOGGER.debug("Discord server error when sending content plans update", exc_info=e)
                m = None
            if m is None:
                return  # Bail out if we couldn't send the message due to a server error
            self.current_message = current_message.content
            notification_sent = True
        if future_message.content != self.future_message:
            edited_at = cast(datetime, future_message.edited_at)
            diff = difflib.unified_diff(
                self.future_message.splitlines(),
                future_message.content.splitlines(),
                fromfile="Previous Plans",
                tofile="Updated Plans",
                lineterm="",
            )
            diff_text = clean_diff("\n".join(diff))
            view = ui.LayoutView()
            view.add_item(
                ui.Container(
                    ui.TextDisplay("## Future Plans Updated"),
                    ui.TextDisplay(f"```diff\n{diff_text[:3900]}\n```"),
                    ui.Separator(),
                    ui.TextDisplay(f"-# Updated at {format_dt(edited_at)}"),
                    accent_color=Color.blue(),
                )
            )
            try:
                m = await self.nosy_webhook.send(view=view, avatar_url=bot.display_avatar.url, wait=True)
            except discord.DiscordServerError as e:  # Discord server error, log and skip
                _LOGGER.debug("Discord server error when sending content plans update", exc_info=e)
                m = None
            if m is None:
                return  # Bail out if we couldn't send the message due to a server error
            self.future_message = future_message.content
            notification_sent = True
        if notification_sent:
            try:
                await self.nosy_webhook.send(
                    f"<@&{constants.NOSY_ROLE}>",
                    avatar_url=bot.display_avatar.url,
                    allowed_mentions=NOSY_ALLOWED_MENTIONS,
                )
            except discord.DiscordServerError as e:  # Discord server error, log and skip
                _LOGGER.debug("Discord server error when sending content plans update", exc_info=e)


async def setup(bot: CBot):  # pragma: no cover
    """Load the event handler for the bot.

    Parameters
    ----------
    bot : CBot
        The bot to load the event handler for.
    """
    await bot.add_cog(Events(bot))
