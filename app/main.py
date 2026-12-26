import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from telegram.error import InvalidToken

from app import __version__
from app.config import Settings
from app.integrations.pricecharting_page import ObscuraCardSource
from app.listing_generator import ListingGenerator
from app.logging_config import configure_logging
from app.photo_links import BasePicPublisher, PhotoPublisher
from app.store import Store
from app.telegram_bot import ListingBot, build_application

logger = logging.getLogger(__name__)


@asynccontextmanager
async def run_bot(settings: Settings) -> AsyncIterator[None]:
    """Poll Telegram while the context is open. Polling needs no open port."""
    if settings.telegram_bot_token is None:
        logger.warning("TELEGRAM_BOT_TOKEN is not set, so the Telegram bot is off")
        yield
        return
    if not settings.telegram_allowed_user_ids:
        logger.warning(
            "TELEGRAM_ALLOWED_USER_IDS is empty, so the bot ignores everyone. "
            "Message it once and copy your user ID from this log."
        )

    # httpx logs every poll at INFO, which would bury everything else.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    store = Store(settings.data_dir / "app.db")
    try:
        source = ObscuraCardSource(settings.obscura_path, settings.obscura_timeout_seconds)
        key = settings.openrouter_api_key
        writer = ListingGenerator(key.get_secret_value() if key else None, settings.openrouter_model)
        bot = ListingBot(settings, store, source, writer, _photo_publisher(settings))
        application = build_application(settings, bot)
        try:
            await application.initialize()
        except InvalidToken:
            raise RuntimeError(
                "Telegram rejected TELEGRAM_BOT_TOKEN. Copy the bot's current token from "
                "@BotFather into .env and start the app again."
            ) from None
        async with application:
            await bot.close_interrupted(application)
            # Catches up if the workbook was locked or deleted last time.
            if problem := await bot.save_tracker():
                logger.warning(problem)
            await application.start()
            try:
                await application.updater.start_polling()
                logger.info("Telegram bot @%s is running", application.bot.username)
                yield
            finally:
                if application.updater.running:
                    await application.updater.stop()
                await application.stop()
    finally:
        store.close()


def _photo_publisher(settings: Settings) -> BasePicPublisher | PhotoPublisher | None:
    if settings.photo_host == "basepic":
        key = settings.basepic_api_key
        if key is None:
            logger.warning("BASEPIC_API_KEY is empty, so BasePic may delete photos after 15 days")
        return BasePicPublisher(
            key.get_secret_value() if key else None, settings.data_dir / "basepic_uploads.jsonl"
        )
    target, key = settings.photo_ssh_target, settings.photo_ssh_key
    folder, base_url = settings.photo_remote_folder, settings.photo_base_url
    if not (target and key and folder and base_url):
        logger.info("Photo links are off: not all PHOTO_ settings are filled in")
        return None
    return PhotoPublisher(target, Path(key), folder, base_url)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Done here rather than at import: uvicorn installs its own log handlers
        # before startup, and ours must replace them to be redacted.
        configure_logging(settings)
        logger.info("Application started (version %s, env %s)", __version__, settings.app_env)
        async with run_bot(settings):
            yield

    app = FastAPI(title="Pokemon eBay listing assistant", version=__version__, lifespan=lifespan)
    app.state.settings = settings

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app


app = create_app()
