from __future__ import annotations

import enum
import os
import re
import sys
import typing
import urllib.parse

from PyQt6.QtCore import QCommandLineParser, QCommandLineOption

from buzz.settings.settings import Settings
from buzz.store.keyring_store import get_password, Key

if typing.TYPE_CHECKING:
    from buzz.model_loader import TranscriptionModel
    from buzz.transcriber.transcriber import OutputFormat, TranscriptionOptions
    from buzz.widgets.application import Application


class CommandLineError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


class CommandLineModelType(enum.Enum):
    WHISPER = "whisper"
    WHISPER_CPP = "whispercpp"
    HUGGING_FACE = "huggingface"
    FASTER_WHISPER = "fasterwhisper"
    OPEN_AI_WHISPER_API = "openaiapi"


class CommandLineDiarizer(enum.Enum):
    MSDD = "msdd"
    SORTFORMER = "sortformer"


DEFAULT_DIARIZER = CommandLineDiarizer.MSDD.value


def parse_command_line(app: Application):
    parser = QCommandLineParser()
    try:
        parse(app, parser)
    except CommandLineError as exc:
        print(f"Error: {str(exc)}\n", file=sys.stderr)
        print(parser.helpText())
        sys.exit(1)

def is_url(path: str) -> bool:
    parsed = urllib.parse.urlparse(path)
    return all([parsed.scheme, parsed.netloc])

def _add_command_options(parser: QCommandLineParser):
    from buzz.model_loader import WhisperModelSize
    from buzz.transcriber.transcriber import Task, get_language_names

    languages = ", ".join(f"{code} ({name})" for code, name in sorted(get_language_names().items()))

    task_option = QCommandLineOption(
        ["t", "task"],
        f"The task to perform. Allowed: {join_values(Task)}. Default: {Task.TRANSCRIBE.value}.",
        "task",
        Task.TRANSCRIBE.value,
    )
    model_type_option = QCommandLineOption(
        ["m", "model-type"],
        f"Model type. Allowed: {join_values(CommandLineModelType)}.",
        "model-type",
        CommandLineModelType.WHISPER.value,
    )
    model_size_option = QCommandLineOption(
        ["s", "model-size"],
        f"Model size. Use only when --model-type is whisper, whispercpp, or fasterwhisper. Allowed: {join_values(WhisperModelSize)}.",
        "model-size",
        WhisperModelSize.TINY.value,
    )
    hugging_face_model_id_option = QCommandLineOption(
        ["hfid"],
        'Hugging Face model ID. Use only when --model-type is huggingface. Example: "openai/whisper-tiny"',
        "id",
    )
    custom_model_id_option = QCommandLineOption(
        ["custom-model-id"],
        "Id of a registered Whisper.cpp custom model. Use only when --model-type is "
        "whispercpp and --model-size is custom.",
        "id",
    )
    language_option = QCommandLineOption(
        ["l", "language"],
        f"Language code. For MMS, use ISO 639-3 (e.g. eng, vie). Whisper languages: {languages}. "
        "Omit to use your file transcription preference or pass --language= for auto-detect with Whisper.",
        "code",
        "",
    )
    initial_prompt_option = QCommandLineOption(
        ["p", "prompt"], "Initial prompt.", "prompt", ""
    )
    word_timestamp_option = QCommandLineOption(
        ["w", "word-timestamps"], "Generate word-level timestamps."
    )
    extract_speech_option = QCommandLineOption(
        ["e", "extract-speech"], "Extract speech from audio before transcribing."
    )
    identify_speakers_option = QCommandLineOption(
        ["identify-speakers"], "Identify speakers in the audio."
    )
    speaker_count_option = QCommandLineOption(
        ["speaker-count"],
        "Number of speakers in the audio. Implies --identify-speakers.",
        "count",
    )
    speaker_diarizer_option = QCommandLineOption(
        ["speaker-diarizer"],
        f"Speaker diarizer algorithm. Allowed: {join_values(CommandLineDiarizer)}. Default: {DEFAULT_DIARIZER}. Implies --identify-speakers.",
        "diarizer",
        DEFAULT_DIARIZER,
    )
    open_ai_access_token_option = QCommandLineOption(
        "openai-token",
        f"OpenAI access token. Use only when --model-type is {CommandLineModelType.OPEN_AI_WHISPER_API.value}. Defaults to your previously saved access token, if one exists.",
        "token",
    )
    output_directory_option = QCommandLineOption(
        ["d", "output-directory"], "Output directory", "directory"
    )
    srt_option = QCommandLineOption(["srt"], "Output result in an SRT file.")
    vtt_option = QCommandLineOption(["vtt"], "Output result in a VTT file.")
    txt_option = QCommandLineOption("txt", "Output result in a TXT file.")
    hide_gui_option = QCommandLineOption("hide-gui", "Hide the main application window.")

    parser.addOptions(
        [
            task_option,
            model_type_option,
            model_size_option,
            hugging_face_model_id_option,
            custom_model_id_option,
            language_option,
            initial_prompt_option,
            word_timestamp_option,
            extract_speech_option,
            identify_speakers_option,
            speaker_count_option,
            speaker_diarizer_option,
            open_ai_access_token_option,
            output_directory_option,
            srt_option,
            vtt_option,
            txt_option,
            hide_gui_option,
        ]
    )

    return {
        "task": task_option,
        "model_type": model_type_option,
        "model_size": model_size_option,
        "hugging_face_model_id": hugging_face_model_id_option,
        "custom_model_id": custom_model_id_option,
        "language": language_option,
        "initial_prompt": initial_prompt_option,
        "word_timestamps": word_timestamp_option,
        "extract_speech": extract_speech_option,
        "identify_speakers": identify_speakers_option,
        "speaker_count": speaker_count_option,
        "speaker_diarizer": speaker_diarizer_option,
        "openai_token": open_ai_access_token_option,
        "output_directory": output_directory_option,
        "srt": srt_option,
        "vtt": vtt_option,
        "txt": txt_option,
        "hide_gui": hide_gui_option,
    }


def _resolve_model(model: TranscriptionModel, explicit_model: bool) -> str:
    from buzz.model_loader import ModelDownloader, ModelType

    if (explicit_model and model.model_type == ModelType.HUGGING_FACE
            and not model.hugging_face_model_id):
        raise CommandLineError("--hfid is required when --model-type is huggingface")
    model_path = model.get_local_model_path()
    if model_path is None:
        ModelDownloader(model=model).run()
        model_path = model.get_local_model_path()
    if model_path is None:
        raise CommandLineError("Model not found")
    return model_path


def _add_transcription_tasks(
    app: Application,
    file_paths: typing.List[str],
    model_path: str,
    transcription_options: TranscriptionOptions,
    output_formats: typing.Set[OutputFormat],
    output_directory: str = "",
    identify_speakers: bool = False,
    speaker_count: typing.Optional[int] = None,
    speaker_diarizer: str = DEFAULT_DIARIZER,
):
    from buzz.transcriber.transcriber import FileTranscriptionOptions, FileTranscriptionTask

    for file_path in file_paths:
        path_is_url = is_url(file_path)
        file_transcription_options = FileTranscriptionOptions(
            file_paths=[file_path] if not path_is_url else None,
            url=file_path if path_is_url else None,
            output_formats=output_formats,
        )
        transcription_task = FileTranscriptionTask(
            file_path=file_path if not path_is_url else None,
            url=file_path if path_is_url else None,
            source=FileTranscriptionTask.Source.FILE_IMPORT
            if not path_is_url
            else FileTranscriptionTask.Source.URL_IMPORT,
            model_path=model_path,
            transcription_options=transcription_options,
            file_transcription_options=file_transcription_options,
            output_directory=output_directory if output_directory != "" else None,
            identify_speakers=identify_speakers,
            speaker_count=speaker_count,
            speaker_diarizer=speaker_diarizer,
        )
        app.add_task(transcription_task, quit_on_complete=True)


def _process_add_output_formats(parser, opts) -> typing.Set[OutputFormat]:
    from buzz.transcriber.transcriber import OutputFormat

    output_formats: typing.Set[OutputFormat] = set()
    if parser.isSet(opts["srt"]):
        output_formats.add(OutputFormat.SRT)
    if parser.isSet(opts["vtt"]):
        output_formats.add(OutputFormat.VTT)
    if parser.isSet(opts["txt"]):
        output_formats.add(OutputFormat.TXT)
    return output_formats


def _handle_add_command(
    app: Application, parser: QCommandLineParser, arguments: typing.List[str]
):
    from buzz.model_loader import (
        ModelType,
        TranscriptionModel,
        WhisperModelSize,
        is_mms_model,
        map_language_from_mms,
        map_language_to_mms,
    )
    from buzz.transcriber.transcriber import Task, TranscriptionOptions, get_language_names
    from buzz.widgets.preferences_dialog.models.file_transcription_preferences import (
        FileTranscriptionPreferences,
    )

    parser.clearPositionalArguments()
    parser.addPositionalArgument("files", "Input file paths", "[file file file...]")

    opts = _add_command_options(parser)
    parser.process(arguments)

    file_paths = parser.positionalArguments()[1:]
    if len(file_paths) == 0:
        raise CommandLineError("No input files")

    settings = Settings().settings
    settings.beginGroup("file_transcriber")
    preferences = FileTranscriptionPreferences.load(settings)
    settings.endGroup()

    task = parse_enum_option(opts["task"], parser, Task)
    explicit_model = any(parser.isSet(opts[key]) for key in (
        "model_type", "model_size", "hugging_face_model_id", "custom_model_id",
    ))
    use_default_model = not explicit_model and preferences.use_default_model
    if explicit_model:
        model_type = parse_enum_option(opts["model_type"], parser, CommandLineModelType)
        model = TranscriptionModel(
            model_type=ModelType[model_type.name],
            whisper_model_size=parse_enum_option(opts["model_size"], parser, WhisperModelSize),
            hugging_face_model_id=parser.value(opts["hugging_face_model_id"]),
            custom_model_id=parser.value(opts["custom_model_id"]) or None,
        )
    elif use_default_model and task != preferences.task:
        model = TranscriptionModel.default(for_translation=task == Task.TRANSLATE)
    else:
        model = preferences.model

    if model.model_type == ModelType.OPEN_AI_WHISPER_API and not parser.isSet(opts["model_type"]):
        raise CommandLineError("Use add --model-type openaiapi to send audio to the OpenAI API")

    explicit_language = parser.isSet(opts["language"])
    language = (parser.value(opts["language"]) if explicit_language else preferences.language) or None
    language_names = get_language_names()
    model_path = None
    if model.model_type == ModelType.HUGGING_FACE:
        model_path = _resolve_model(model, explicit_model)
    if model_path is not None and (
        is_mms_model(model.hugging_face_model_id) or is_mms_model(model_path)
    ):
        language = map_language_to_mms(language.strip().lower() if language else None)
        if not re.fullmatch(r"[a-z]{3}", language):
            if explicit_language or not explicit_model:
                raise CommandLineError("Use a three-letter ISO 639-3 language code for MMS")
            language = map_language_to_mms(None)
    elif language is not None and language not in language_names:
        if explicit_language or not explicit_model:
            raise CommandLineError("Invalid language option")
        mapped_language = map_language_from_mms(language)
        language = mapped_language if mapped_language in language_names else None

    output_formats = _process_add_output_formats(parser, opts)

    openai_access_token = parser.value(opts["openai_token"])
    if model.model_type == ModelType.OPEN_AI_WHISPER_API and openai_access_token == "":
        openai_access_token = get_password(key=Key.OPENAI_API_KEY)
        if openai_access_token == "":
            raise CommandLineError("No OpenAI access token found")

    transcription_options = TranscriptionOptions(
        model=model,
        task=task,
        language=language,
        initial_prompt=parser.value(opts["initial_prompt"]),
        word_level_timings=parser.isSet(opts["word_timestamps"]),
        extract_speech=parser.isSet(opts["extract_speech"]),
        openai_access_token=openai_access_token,
        use_default_model=use_default_model,
        use_default_language=not explicit_language and preferences.use_default_language,
    )
    try:
        transcription_options.validate_model_for_task()
    except ValueError as exc:
        raise CommandLineError(str(exc)) from exc
    if model_path is None:
        model_path = _resolve_model(model, explicit_model)

    identify_speakers = (
        parser.isSet(opts["identify_speakers"])
        or parser.isSet(opts["speaker_count"])
        or parser.isSet(opts["speaker_diarizer"])
    )

    speaker_count_str = parser.value(opts["speaker_count"])
    speaker_count = None
    if speaker_count_str:
        try:
            speaker_count = int(speaker_count_str)
        except ValueError:
            raise CommandLineError("--speaker-count must be an integer")

    diarizer = parse_enum_option(opts["speaker_diarizer"], parser, CommandLineDiarizer).value

    _add_transcription_tasks(
        app,
        file_paths,
        model_path,
        transcription_options,
        output_formats,
        parser.value(opts["output_directory"]),
        identify_speakers=identify_speakers,
        speaker_count=speaker_count,
        speaker_diarizer=diarizer,
    )

    if parser.isSet(opts["hide_gui"]):
        app.hide_main_window = True


def _parse_startup_command(
    parser: QCommandLineParser, arguments: list[str]
) -> tuple[bool, list[str] | None]:
    parser.addPositionalArgument("<command>", "One of the following commands:\n- add")
    help_option = parser.addHelpOption()
    version_option = parser.addVersionOption()
    valid = parser.parse(arguments)
    args = parser.positionalArguments()

    if args and args[0] == "add":
        return False, arguments
    if args and len(arguments) == len(args) + 1 and all(os.path.isfile(path) for path in args):
        return False, [arguments[0], "add", *args]

    interactive = valid and not (
        parser.isSet(help_option) or parser.isSet("help-all") or parser.isSet(version_option)
    )
    return interactive, None


def allows_initial_language_prompt(arguments: list[str]) -> bool:
    interactive, _ = _parse_startup_command(QCommandLineParser(), arguments)
    return interactive


def parse(app: Application, parser: QCommandLineParser):
    arguments = app.arguments()
    _, add_arguments = _parse_startup_command(parser, arguments)
    if add_arguments is not None:
        _handle_add_command(app, parser, add_arguments)
    elif not parser.positionalArguments():
        parser.process(app)

T = typing.TypeVar("T", bound=enum.Enum)


def parse_enum_option(
    option: QCommandLineOption, parser: QCommandLineParser, enum_class: typing.Type[T]
) -> T:
    try:
        return enum_class(parser.value(option))
    except ValueError:
        raise CommandLineError(f"Invalid value for --{option.names()[-1]} option.")


def join_values(enum_class: typing.Type[enum.Enum]) -> str:
    return ", ".join([v.value for v in enum_class])
