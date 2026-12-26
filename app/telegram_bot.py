"""The Telegram bot: the app's user interface.

Updates are handled one at a time (python-telegram-bot's default), so two quick taps
cannot act on the same card at once.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatType
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from app.config import Settings
from app.domain.pricecharting_url import (
    InvalidPriceChartingUrl,
    PriceChartingRef,
    parse_pricecharting_url,
)
from app.ebay_csv import CsvError, build_drafts_csv
from app.excel_tracker import CANCELLED, FILE_NAME, ON_QUEUE, TrackerError, TrackerRow, update_tracker
from app.integrations.pricecharting_page import (
    CardPage,
    CardPageBlocked,
    CardPageError,
    card_from_link,
)
from app.listing_generator import (
    MAX_TITLE,
    CardFacts,
    ListingError,
    ListingText,
    check_description,
    check_title,
    language_from_set,
)
from app.photo_links import PhotoLinkError, check_links
from app.photos import MAX_PHOTO_BYTES, InvalidPhoto, save_photo
from app.pricing import (
    MixedCurrencies,
    NoValidSales,
    Pricing,
    calculate_pricing,
    newest_ungraded,
    to_pennies,
)
from app.store import Listing, State, Store, Workflow

logger = logging.getLogger(__name__)

CardSource = Callable[[PriceChartingRef], Awaitable[CardPage]]
ListingWriter = Callable[[CardFacts], Awaitable[ListingText]]
PhotoLinker = Callable[[list[Path]], Awaitable[dict[Path, str]]]

LISTING_CURRENCY = "GBP"

CONDITIONS = {
    "nm": "Near Mint",
    "lp": "Lightly Played",
    "mp": "Moderately Played",
    "hp": "Heavily Played",
    "dmg": "Damaged",
}
# The names eBay shows for these conditions. It has no "Damaged" option.
_EBAY_CONDITIONS = {
    "Near Mint": "Near mint or better",
    "Lightly Played": "Lightly played (Excellent)",
    "Moderately Played": "Moderately played (Very good)",
    "Heavily Played": "Heavily played (Poor)",
    "Damaged": "eBay has no Damaged option; Heavily played (Poor) is its lowest",
}
_UPLOAD_STEPS = """To upload it:
1. On a computer, open ebay.co.uk/sh/reports, then Upload > Upload template, and choose this file.
2. Check eBay's results report for errors.
3. Open each draft, {photos}, set the condition below and fill in the item specifics.

Nothing is for sale until you publish the draft on eBay. Then set the card's Listing Status to "Active" in the Excel sheet."""
_MAX_MESSAGE = 4000
_SYMBOLS = {"USD": "$", "GBP": "£"}
_OUT_OF_DATE = "That button is out of date. Use /status to see what's next."
_BAD_PRICE = "Please send a price in pounds, such as 4.50"
_EDIT_PROMPTS = {
    "title": f"Send the new title, up to {MAX_TITLE} characters.",
    "description": "Send the new description.",
    "price": "Send the new price in pounds, such as 4.50",
}

HELP = """Send me a PriceCharting card link and I'll look up its recent ungraded sales. If PriceCharting blocks me, I'll ask you for the price.

Then I'll ask for the card's condition and photos, write the eBay title and description, and add the card to your Excel sheet. You can change anything before approving it.

/status - the card I'm waiting on
/queue - all unfinished cards
/csv - make an eBay upload file from your approved cards
/csv 1 FRONT-LINK BACK-LINK - the same for card 1, with your own photo links
/cancel - stop the current card, or /cancel 12 for card 12
/stats - totals
/help - this message"""


class ListingBot:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        card_source: CardSource,
        listing_writer: ListingWriter,
        photo_linker: PhotoLinker | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._card_source = card_source
        self._listing_writer = listing_writer
        self._photo_linker = photo_linker

    def register(self, application: Application) -> None:
        application.add_handler(TypeHandler(Update, self.check_access), group=-1)
        application.add_handler(CommandHandler(["start", "help"], self.help))
        application.add_handler(CommandHandler("status", self.status))
        application.add_handler(CommandHandler("queue", self.queue))
        application.add_handler(CommandHandler("csv", self.csv))
        application.add_handler(CommandHandler("cancel", self.cancel))
        application.add_handler(CommandHandler("stats", self.stats))
        application.add_handler(CallbackQueryHandler(self.choose_condition, r"^condition:\d+:\w+$"))
        application.add_handler(CallbackQueryHandler(self.retry, r"^retry:\d+$"))
        application.add_handler(CallbackQueryHandler(self.write, r"^write:\d+$"))
        application.add_handler(CallbackQueryHandler(self.review, r"^(approve|edit|stop):"))
        application.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, self.photo))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.text))
        application.add_handler(MessageHandler(filters.COMMAND, self.help))
        application.add_error_handler(self.on_error)

    async def check_access(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Drop everything except new messages and taps from allowed users in private chats."""
        user, chat = update.effective_user, update.effective_chat
        if user is None or user.id not in self._settings.telegram_allowed_user_ids:
            logger.warning("Ignored Telegram user ID %s: not allowed", user.id if user else None)
            raise ApplicationHandlerStop
        if chat is None or chat.type != ChatType.PRIVATE:
            raise ApplicationHandlerStop
        if update.message is None and update.callback_query is None:
            raise ApplicationHandlerStop

    async def help(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_chat.send_message(HELP)

    async def status(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        workflow = self._store.current(update.effective_user.id)
        if workflow is None:
            await update.effective_chat.send_message(
                "I'm not waiting for anything. Send a PriceCharting link to start a card."
            )
            return
        self._store.start_edit(workflow.id, None)
        await self._ask_next(update, workflow)

    async def queue(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        workflows = self._store.unfinished(update.effective_user.id)
        exported = {x.workflow_id for x in self._store.approved(update.effective_user.id) if x.exported}
        lines = [
            f"{w.id}. {_title(w)} - {'in an eBay file' if w.id in exported else _progress(w)}"
            for w in workflows[-50:]
        ]
        # Telegram allows 100 buttons; the newest cards matter most.
        buttons = [
            [InlineKeyboardButton(f"Write listing for card {w.id}", callback_data=f"write:{w.id}")]
            for w in workflows[-50:]
            if w.can_write_listing
        ]
        await update.effective_chat.send_message(
            "\n".join(lines) or "No unfinished cards.",
            reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
        )

    async def csv(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Send an eBay drafts file: new approved cards, or the card numbers given."""
        chat = update.effective_chat
        approved = self._store.approved(update.effective_user.id)
        own_links = [arg for arg in context.args or () if "://" in arg]
        if own_links and (len(own_links) != 2 or len(context.args) != 3):
            await chat.send_message(
                "To use your own photo links, send one card number, then the front and back"
                " links with spaces between them: /csv 1 FRONT-LINK BACK-LINK"
            )
            return
        if context.args:
            wanted = set(context.args) - set(own_links)
            listings = [x for x in approved if str(x.workflow_id) in wanted]
            if unknown := wanted - {str(x.workflow_id) for x in listings}:
                await chat.send_message(f"Not an approved card: {', '.join(sorted(unknown))}.")
                return
        else:
            listings = [x for x in approved if not x.exported]
        if not listings:
            text = "No approved cards are waiting. Approve a listing first, then send /csv."
            if approved:
                numbers = " ".join(str(x.workflow_id) for x in approved)
                text = (
                    f"Every approved card is already in a file ({numbers}). To put one in a new "
                    f"file, send its number, such as /csv {approved[-1].workflow_id}. "
                    "Uploading a card twice makes two drafts."
                )
            await chat.send_message(text)
            return

        links: dict[int, list[str]] = {}
        if own_links:
            try:
                await check_links(own_links)
            except PhotoLinkError as exc:
                await chat.send_message(f"{exc}\nNo file was made.")
                return
            links = {listings[0].workflow_id: own_links}
        try:
            links = links or await self._photo_links(update, listings)
        except PhotoLinkError as exc:
            # The file is still useful: eBay accepts drafts without photos.
            await chat.send_message(f"{exc}\nThis file has no photos, so add them on eBay.")
        try:
            content = build_drafts_csv(self._settings.data_dir, listings, links)
        except CsvError as exc:
            await chat.send_message(str(exc))
            return
        name = f"ebay-drafts-{datetime.now():%Y%m%d-%H%M%S}.csv"
        folder = self._settings.data_dir / "ebay_uploads"
        folder.mkdir(exist_ok=True)
        (folder / name).write_bytes(content)
        count = f"{len(listings)} card" + ("s" if len(listings) > 1 else "")
        caption = f"eBay drafts file with {count}.\nCopy on the server: data/{folder.name}/{name}"
        await chat.send_document(content, filename=name, caption=caption)
        self._store.mark_exported([x.workflow_id for x in listings], name)
        # Two messages, so a long list of cards can't push the steps over Telegram's limit.
        photos = "check its two photos" if links else "add its photos"
        await chat.send_message(_UPLOAD_STEPS.format(photos=photos))
        lines = [self._finish_line(x, bool(links)) for x in listings]
        for message in _join(lines, _MAX_MESSAGE):
            await chat.send_message(message)

    async def _photo_links(self, update: Update, listings: list[Listing]) -> dict[int, list[str]]:
        """Upload the photos and return each card's links, front first."""
        if self._photo_linker is None:
            return {}
        await update.effective_chat.send_message("Uploading the photos...")
        folder = self._settings.data_dir
        photos = {
            x.workflow_id: [folder / path for path in self._store.photo_paths(x.workflow_id)]
            for x in listings
        }
        links = await self._photo_linker([photo for paths in photos.values() for photo in paths])
        return {card: [links[photo] for photo in paths] for card, paths in photos.items()}

    def _finish_line(self, listing: Listing, has_links: bool) -> str:
        """What the file cannot carry, for the user to enter on eBay."""
        workflow = self._store.get(listing.workflow_id)
        photos = self._settings.data_dir / "images" / str(workflow.id)
        where = "" if has_links else f"Photos: {photos}\n"
        return (
            f"{listing.sku}: {_title(workflow)}\n"
            f"Condition: Ungraded, {_EBAY_CONDITIONS[workflow.condition or '']}\n"
            f"Card number: {workflow.collector_number or 'not known'}\n"
            f"{where}"
        )

    async def stats(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        counts = self._store.count_by_state(update.effective_user.id)
        finished = {State.PUBLISHED, State.FAILED, State.CANCELLED}
        await update.effective_chat.send_message(
            f"Cards started: {sum(counts.values())}\n"
            f"Unfinished: {sum(n for state, n in counts.items() if state not in finished)}\n"
            f"Published: {counts.get(State.PUBLISHED, 0)}\n"
            f"Failed: {counts.get(State.FAILED, 0)}\n"
            f"Cancelled: {counts.get(State.CANCELLED, 0)}"
        )

    async def cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user_id = update.effective_user.id
        if context.args:
            wanted = context.args[0]
            matches = [w for w in self._store.unfinished(user_id) if str(w.id) == wanted]
            workflow = matches[0] if matches else None
        else:
            workflow = self._store.current(user_id)
        if workflow is None:
            text = "Nothing to cancel. /queue lists unfinished cards; use /cancel with its number."
        else:
            await self._cancel(update, workflow)
            return
        await update.effective_chat.send_message(text)

    async def _cancel(self, update: Update, workflow: Workflow) -> None:
        listing = self._store.listing(workflow.id)
        self._store.transition(workflow.id, State.CANCELLED)
        text = f"Cancelled card {workflow.id}: {_title(workflow)}."
        if listing is not None:
            text += f"\n{await self.save_tracker() or 'The Excel sheet shows it as cancelled.'}"
        if listing is not None and listing.exported:
            text += f"\nIf you uploaded its file, delete {listing.sku} on eBay too."
        await update.effective_chat.send_message(text)

    async def text(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        workflow = self._store.current(update.effective_user.id)
        listing = workflow and self._store.listing(workflow.id)
        if workflow and listing and listing.editing:
            await self._apply_edit(update, workflow, listing.editing)
            return
        if workflow and workflow.state is State.AWAITING_PRICE and "://" not in update.message.text:
            price = _parse_price(update.message.text.strip())
            if price is None:
                await update.message.reply_text(_BAD_PRICE)
                return
            await self._ask_next(update, self._store.set_asking_price(workflow.id, price))
            return
        try:
            ref = parse_pricecharting_url(update.message.text)
        except InvalidPriceChartingUrl as exc:
            await update.message.reply_text(str(exc))
            return
        await self._start(update, ref)

    async def retry(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        workflow_id = int(query.data.split(":")[1])
        workflow = self._store.for_user(workflow_id, update.effective_user.id)
        if workflow is None or workflow.state is not State.FAILED:
            return
        await query.edit_message_reply_markup(None)
        await self._start(update, parse_pricecharting_url(workflow.source_url))

    async def _start(self, update: Update, ref: PriceChartingRef) -> None:
        user, chat = update.effective_user, update.effective_chat
        waiting = self._store.current(user.id)
        if waiting is not None:
            await chat.send_message(_busy(waiting))
            return

        workflow = self._store.create_workflow(user.id, chat.id, ref.url)
        progress = None
        try:
            progress = await chat.send_message("Looking up the card and its recent sales...")
            self._store.transition(workflow.id, State.RESEARCHING)
            try:
                page = await self._card_source(ref)
                next_state = State.AWAITING_CONDITION
            except CardPageBlocked:
                page = card_from_link(ref)
                if page is None:
                    raise CardPageError(
                        "PriceCharting is blocking automatic lookups, and this short link doesn't "
                        "name the card. Open it in your browser and send me the full address."
                    ) from None
                next_state = State.AWAITING_PRICE
            workflow = self._store.save_research(workflow.id, page)
            if next_state is State.AWAITING_PRICE:
                text = "PriceCharting is blocking automatic lookups, so I need the price from you."
            else:
                text = self._research_text(workflow)
            workflow = self._store.transition(workflow.id, next_state)
        except Exception as exc:
            if isinstance(exc, CardPageError):
                reason = str(exc)
            else:
                logger.exception("Research failed for workflow %s", workflow.id)
                reason = "Something went wrong while looking up that card."
            # Without this the unfinished card would block every new link.
            self._store.transition(workflow.id, State.FAILED, reason)
            await self._replace(progress, chat, reason, _retry_button(workflow.id))
            return
        await self._replace(progress, chat, text)
        await self._ask_next(update, workflow)

    async def _replace(
        self, progress: Message | None, chat, text: str, markup: InlineKeyboardMarkup | None = None
    ) -> None:
        try:
            if progress is not None:
                await progress.edit_text(text, reply_markup=markup)
                return
        except TelegramError:
            logger.warning("Could not edit the progress message; sending a new one")
        await chat.send_message(text, reply_markup=markup)

    async def choose_condition(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        _, workflow_id, code = query.data.split(":")
        workflow = self._store.for_user(int(workflow_id), update.effective_user.id)
        if (
            workflow is None
            or workflow.state is not State.AWAITING_CONDITION
            or code not in CONDITIONS
        ):
            await update.effective_chat.send_message(_OUT_OF_DATE)
            return
        workflow = self._store.set_condition(workflow.id, CONDITIONS[code])
        await query.edit_message_text(f"Condition: {workflow.condition}")
        await self._ask_next(update, workflow)

    async def photo(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.message
        workflow = self._store.current(update.effective_user.id)
        if workflow is None or workflow.state is not State.AWAITING_PHOTOS:
            await message.reply_text("I'm not waiting for a photo. Use /status to see what's next.")
            return
        # The last photo size is the largest.
        attachment = message.photo[-1] if message.photo else message.document
        side = workflow.missing_side
        try:
            if (attachment.file_size or 0) > MAX_PHOTO_BYTES:
                raise InvalidPhoto("That photo is too large. The limit is 12 MB.")
            file = await attachment.get_file()
            data = bytes(await file.download_as_bytearray())
            images_dir = self._settings.data_dir / "images"
            path, digest = save_photo(images_dir, workflow.id, side, data)
        except InvalidPhoto as exc:
            await message.reply_text(str(exc))
            return
        except TelegramError:
            logger.exception("Photo download failed")
            await message.reply_text("I couldn't download that photo. Please send it again.")
            return
        relative = path.relative_to(self._settings.data_dir).as_posix()
        workflow = self._store.add_image(workflow.id, side, relative, digest)
        await message.reply_text(f"Saved the {side} photo.")
        if workflow.can_write_listing:
            await self._write_listing(update, workflow)
        else:
            await self._ask_next(update, workflow)

    async def write(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        user_id = update.effective_user.id
        workflow = self._store.for_user(int(query.data.split(":")[1]), user_id)
        if workflow is None or not workflow.can_write_listing:
            await update.effective_chat.send_message(_OUT_OF_DATE)
        elif (waiting := self._store.current(user_id)) is not None:
            await update.effective_chat.send_message(_busy(waiting))
        else:
            await self._write_listing(update, workflow)

    async def _write_listing(self, update: Update, workflow: Workflow) -> None:
        chat = update.effective_chat
        if workflow.state is State.AWAITING_PHOTOS:
            workflow = self._store.transition(workflow.id, State.GENERATING_LISTING)
        progress = await chat.send_message("Writing the eBay title and description...")
        assert workflow.card_name and workflow.set_name and workflow.condition
        facts = CardFacts(
            name=workflow.card_name,
            set_name=workflow.set_name,
            collector_number=workflow.collector_number,
            condition=workflow.condition,
            language=language_from_set(workflow.set_name),
        )
        try:
            written = await self._listing_writer(facts)
        except Exception as exc:
            if isinstance(exc, ListingError):
                reason = str(exc)
            else:
                logger.exception("Writing the listing failed for workflow %s", workflow.id)
                reason = "Something went wrong while writing the listing."
            button = InlineKeyboardButton("Try again", callback_data=f"write:{workflow.id}")
            await self._replace(
                progress,
                chat,
                f"{reason}\nCard {workflow.id} is saved. You can also try again from /queue.",
                InlineKeyboardMarkup([[button]]),
            )
            return
        self._store.save_listing(
            workflow.id,
            title=written.title,
            description=written.description,
            suggested_price=self._suggested_price(workflow.id),
            currency=LISTING_CURRENCY,
            model=written.model,
        )
        problem = await self.save_tracker()
        await self._replace(
            progress, chat, problem or f"Added to {FILE_NAME} with the status \"{ON_QUEUE}\"."
        )
        await self._ask_next(update, self._store.get(workflow.id))

    async def review(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle the buttons under a listing preview."""
        query, chat = update.callback_query, update.effective_chat
        await query.answer()
        action, workflow_id, detail = query.data.split(":")
        workflow = self._store.for_user(int(workflow_id), update.effective_user.id)
        listing = self._store.listing(workflow.id) if workflow else None
        if workflow is None or listing is None or workflow.state is not State.AWAITING_APPROVAL:
            await chat.send_message(_OUT_OF_DATE)
            return
        if action == "stop":
            await self._cancel(update, workflow)
        elif action == "edit" and detail in _EDIT_PROMPTS:
            self._store.start_edit(workflow.id, detail)
            await chat.send_message(f"{_EDIT_PROMPTS[detail]}\nUse /status to leave it as it is.")
        elif action == "approve":
            if detail != str(listing.revision):
                await chat.send_message("This listing has changed since that preview.")
                await self._ask_next(update, workflow)
            elif listing.price is None:
                await chat.send_message("Set a price first, using the Change price button.")
            else:
                self._store.start_edit(workflow.id, None)
                self._store.transition(
                    workflow.id, State.APPROVED, f"revision {listing.revision}"
                )
                await query.edit_message_reply_markup(None)
                await chat.send_message(
                    f"Approved card {workflow.id}. It stays \"{ON_QUEUE}\" and is not on eBay yet. "
                    "Send /csv to make an eBay upload file, or send another link first."
                )

    async def _apply_edit(self, update: Update, workflow: Workflow, field: str) -> None:
        value = update.message.text.strip()
        if field == "price":
            price = _parse_price(value)
            problem = None if price else _BAD_PRICE
            value = str(price)
        else:
            problem = check_title(value) if field == "title" else check_description(value)
        if problem:
            await update.message.reply_text(problem)
            return
        self._store.edit_listing(workflow.id, field, value)
        if warning := await self.save_tracker():
            await update.message.reply_text(warning)
        await self._ask_next(update, workflow)

    def _suggested_price(self, workflow_id: int) -> Decimal | None:
        """The competitive price in pounds, if there are sales and an exchange rate."""
        pricing = self._pricing(workflow_id)
        if pricing is None:
            return None
        if pricing.currency == LISTING_CURRENCY:
            return pricing.competitive
        rate = self._settings.usd_to_gbp_rate
        if pricing.currency != "USD" or rate is None:
            return None
        return to_pennies(pricing.competitive * rate) or None

    def _pricing(self, workflow_id: int) -> Pricing | None:
        try:
            return self._calculate(workflow_id)
        except (NoValidSales, MixedCurrencies):
            return None

    def _calculate(self, workflow_id: int) -> Pricing:
        return calculate_pricing(
            self._store.transactions(workflow_id),
            competitive_multiplier=self._settings.competitive_multiplier,
            premium_multiplier=self._settings.premium_multiplier,
        )

    async def save_tracker(self) -> str | None:
        """Copy every listing to Excel. Return a message for the user if that failed."""
        rows = [self._tracker_row(listing) for listing in self._store.listings()]
        try:
            await asyncio.to_thread(update_tracker, self._settings.data_dir, rows)
        except TrackerError as exc:
            return str(exc)
        except Exception:
            logger.exception("Updating the Excel sheet failed")
            return "The Excel sheet could not be updated. The card is saved in the database."
        return None

    def _tracker_row(self, listing: Listing) -> TrackerRow:
        workflow = self._store.get(listing.workflow_id)
        return TrackerRow(
            sku=listing.sku,
            card_name=workflow.card_name or "",
            set_name=workflow.set_name or "",
            collector_number=workflow.collector_number,
            language=language_from_set(workflow.set_name or ""),
            condition=workflow.condition or "",
            source_url=workflow.source_url,
            # A card named from its link has no PriceCharting ID.
            product_id=workflow.product_id if (workflow.product_id or "").isdigit() else "",
            pricing=self._pricing(workflow.id),
            sales=tuple(newest_ungraded(self._store.transactions(workflow.id))),
            suggested_price=listing.suggested_price,
            price=listing.price,
            price_currency=listing.currency,
            title=listing.title,
            description=listing.description,
            created=listing.created_at.date(),
            status=CANCELLED if workflow.state is State.CANCELLED else ON_QUEUE,
        )

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        logger.error("Telegram update failed", exc_info=context.error)
        if isinstance(update, Update) and update.effective_chat:
            try:
                await update.effective_chat.send_message(
                    "Something went wrong. Use /status to see where we are."
                )
            except TelegramError:
                logger.warning("Could not report the error to the user")

    async def close_interrupted(self, application: Application) -> None:
        for workflow in self._store.fail_interrupted():
            try:
                await application.bot.send_message(
                    workflow.chat_id,
                    "I was restarted while looking up a card, so that lookup stopped.",
                    reply_markup=_retry_button(workflow.id),
                )
            except TelegramError:
                logger.warning("Could not tell the user about workflow %s", workflow.id)

    async def _ask_next(self, update: Update, workflow: Workflow) -> None:
        text, markup = f"Card {workflow.id}: {_title(workflow)}\n", None
        if workflow.state is State.AWAITING_PRICE:
            text += (
                "I read the name from your link. If it's wrong, send /cancel.\n\n"
                "What price do you want, in pounds? Send a number, such as 4.50. "
                f"You can check recent sales here:\n{workflow.source_url}"
            )
        elif workflow.state is State.AWAITING_CONDITION:
            text += "What condition is your card in?"
            markup = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton(label, callback_data=f"condition:{workflow.id}:{code}")]
                    for code, label in CONDITIONS.items()
                ]
            )
        elif workflow.missing_side:
            text += (
                f"Send a photo of the {workflow.missing_side} of the card. "
                "Sending it as a file keeps full quality."
            )
        elif workflow.state is State.AWAITING_APPROVAL:
            listing = self._store.listing(workflow.id)
            assert listing is not None
            text, markup = _preview(workflow, listing), _review_buttons(listing)
        await update.effective_chat.send_message(text, reply_markup=markup)

    def _research_text(self, workflow: Workflow) -> str:
        lines = [workflow.card_name or "", workflow.set_name or "", ""]
        try:
            pricing = self._calculate(workflow.id)
        except (NoValidSales, MixedCurrencies) as exc:
            lines += [str(exc), "I can't suggest a price from sales."]
        else:
            lines += _pricing_lines(pricing, self._settings.usd_to_gbp_rate)
        if workflow.ungraded_estimate is not None:
            estimate = _money(workflow.ungraded_estimate, workflow.estimate_currency or "")
            lines += ["", f"PriceCharting's own estimate: {estimate} (not an average of sales)"]
        return "\n".join(lines)


def _pricing_lines(p: Pricing, usd_to_gbp: Decimal | None) -> list[str]:
    def money(value: Decimal) -> str:
        text = _money(value, p.currency)
        if p.currency == "USD" and usd_to_gbp:
            text += f" (about {_money(to_pennies(value * usd_to_gbp), 'GBP')})"
        return text

    age = {0: "today", 1: "yesterday"}.get(p.days_since_newest, f"{p.days_since_newest} days ago")
    lines = [
        f"Newest {p.count} ungraded sales" if p.count > 1 else "Only 1 ungraded sale",
        f"{_day(p.oldest_sale)} to {_day(p.newest_sale)}, latest {age}",
        f"Average: {money(p.average)}",
        f"Median: {money(p.median)}",
        f"Range: {_money(p.minimum, p.currency)} to {_money(p.maximum, p.currency)}",
    ]
    if p.standard_deviation is not None:
        lines.append(f"Standard deviation: {_money(p.standard_deviation, p.currency)}")
    if p.outliers:
        unusual = ", ".join(_money(price, p.currency) for price in p.outliers)
        lines.append(f"Unusual prices, still included: {unusual}")
    lines += [
        "",
        "Suggested prices",
        f"Competitive: {money(p.competitive)}",
        f"Market: {money(p.market)}",
        f"Premium: {money(p.premium)}",
        "",
        "These sales mix card conditions.",
    ]
    if p.currency == "USD" and not usd_to_gbp:
        lines.append("Prices are in US dollars. Set USD_TO_GBP_RATE in .env to see pounds.")
    return lines


def _money(value: Decimal, currency: str) -> str:
    symbol = _SYMBOLS.get(currency)
    return f"{symbol}{value:,.2f}" if symbol else f"{value:,.2f} {currency}"


def _day(value: date) -> str:
    return f"{value.day} {value:%b %Y}"


def _title(workflow: Workflow) -> str:
    if workflow.card_name is None:
        return workflow.source_url
    return f"{workflow.card_name}, {workflow.set_name}"


def _progress(workflow: Workflow) -> str:
    if workflow.state is State.AWAITING_PRICE:
        return "needs a price"
    if workflow.state is State.AWAITING_CONDITION:
        return "needs a condition"
    if workflow.state is State.AWAITING_PHOTOS:
        side = workflow.missing_side
        return f"needs the {side} photo" if side else "ready to write the listing"
    if workflow.state is State.GENERATING_LISTING:
        return "listing not written yet"
    if workflow.state is State.APPROVED:
        return "approved, on queue for eBay"
    return workflow.state.replace("_", " ").lower()


def _join(lines: list[str], limit: int) -> list[str]:
    """Join lines into as few messages as fit the limit."""
    messages = [lines[0]]
    for line in lines[1:]:
        if len(messages[-1]) + 1 + len(line) > limit:
            messages.append(line)
        else:
            messages[-1] += f"\n{line}"
    return messages


def _busy(workflow: Workflow) -> str:
    return (
        f"Card {workflow.id} ({_title(workflow)}) isn't finished. "
        "Use /status to carry on with it or /cancel to stop it."
    )


def _preview(workflow: Workflow, listing: Listing) -> str:
    price = "not set" if listing.price is None else _money(listing.price, listing.currency)
    return (
        f"Listing for card {workflow.id} ({listing.sku})\n\n"
        f"Title ({len(listing.title)}/{MAX_TITLE}):\n{listing.title}\n\n"
        f"Description:\n{listing.description}\n\n"
        f"Condition: {workflow.condition}\nPrice: {price}"
    )


def _review_buttons(listing: Listing) -> InlineKeyboardMarkup:
    def button(label: str, action: str, detail: object) -> InlineKeyboardButton:
        data = f"{action}:{listing.workflow_id}:{detail}"
        return InlineKeyboardButton(label, callback_data=data)

    return InlineKeyboardMarkup(
        [
            [button("Approve", "approve", listing.revision)],
            [button("Edit title", "edit", "title"), button("Edit description", "edit", "description")],
            [button("Change price", "edit", "price"), button("Cancel", "stop", "")],
        ]
    )


def _parse_price(text: str) -> Decimal | None:
    match = re.fullmatch(r"£?\s*([0-9]{1,6}(?:\.[0-9]{1,2})?)", text)
    price = to_pennies(Decimal(match[1])) if match else None
    return price or None


def _retry_button(workflow_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("Try again", callback_data=f"retry:{workflow_id}")]]
    )


def build_application(
    settings: Settings,
    bot: ListingBot,
    builder: ApplicationBuilder | None = None,
) -> Application:
    assert settings.telegram_bot_token is not None
    builder = builder or ApplicationBuilder()
    application = builder.token(settings.telegram_bot_token.get_secret_value()).build()
    bot.register(application)
    return application
