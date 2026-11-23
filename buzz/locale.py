import gettext
from collections.abc import Callable

from buzz.assets import get_path
from buzz.settings.settings import (
    APP_NAME,
    DEFAULT_TRANSCRIPTION_LANGUAGE,
    DEFAULT_UI_LOCALE,
    Settings,
)

locale_dir = get_path("locale")
gettext.bindtextdomain("buzz", locale_dir)

FIRST_RUN_LANGUAGES = {
    "en_US": "English",
    "vi_VN": "Tiếng Việt",
    "hi_IN": "हिन्दी",
    "id_ID": "Bahasa Indonesia",
    "pt_BR": "Português (Brasil)",
    "es_ES": "Español",
}

SYSTEM_UI_LOCALES = {
    "vi": "vi_VN",
    "hi": "hi_IN",
    "id": "id_ID",
    "pt": "pt_BR",
    "es": "es_ES",
}

TRANSCRIPTION_LANGUAGES = {
    **{ui_locale: language for language, ui_locale in SYSTEM_UI_LOCALES.items()},
    "en_US": "en",
}


def select_initial_ui_locale(
    settings: Settings,
    system_ui_language: str,
    choose_language: Callable[[], str | None] | None = None,
) -> str:
    if settings.contains(Settings.Key.UI_LOCALE):
        return settings.ui_locale()

    language = system_ui_language.lower().replace("_", "-").split("-", 1)[0]
    locale = SYSTEM_UI_LOCALES.get(language)
    if locale is None and choose_language is None:
        return DEFAULT_UI_LOCALE
    if locale is None:
        # Closing the picker keeps the default; save it so we ask only once.
        locale = choose_language() or DEFAULT_UI_LOCALE
    settings.set_value(Settings.Key.UI_LOCALE, locale)
    return locale


def load_ui_translation(locale: str) -> None:
    global translation, _active_ui_locale
    locale = locale or DEFAULT_UI_LOCALE
    translation = gettext.translation(
        APP_NAME.lower(), locale_dir, languages=[locale], fallback=True
    )
    _active_ui_locale = locale


def get_active_ui_locale() -> str:
    return _active_ui_locale


def default_transcription_language() -> str:
    return TRANSCRIPTION_LANGUAGES.get(_active_ui_locale, DEFAULT_TRANSCRIPTION_LANGUAGE)


def _(message: str) -> str:
    return translation.gettext(message)


load_ui_translation(Settings().ui_locale())
