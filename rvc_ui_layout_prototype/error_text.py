"""Turn library and OS exceptions into Japanese source messages.

The UI translates Japanese source text through the i18n ``desktop`` catalog.
Raw library messages (PortAudio, Windows file errors, CUDA) are English and
never match the catalog, so they would reach Korean/Japanese/Chinese users
untranslated. Every message returned here has a catalog entry; the original
exception text stays in logs and diagnostics only.
"""
import errno
import re

AUDIO_OPEN_FAILED = "オーディオデバイスを開けませんでした。"

# PortAudio error codes (portaudio.h PaErrorCode).
_PORTAUDIO = {
    -9999: "オーディオドライバーでエラーが発生しました。他のアプリが排他モードで使用していないか確認してください。",
    -9998: "オーディオデバイスがこのチャンネル数に対応していません。",
    -9997: "オーディオデバイスがこのサンプリングレートに対応していません。",
    -9996: "選択したオーディオデバイスが見つかりません。オーディオを更新してから選び直してください。",
    -9994: "オーディオデバイスがこの音声形式に対応していません。",
    -9993: "この入力と出力の組み合わせでは開けません。同じ方式（ASIO・WASAPI・MME など）のデバイスを選択してください。",
    -9987: "オーディオデバイスの応答がありません。",
    -9985: "オーディオデバイスを使用できません。他のアプリが使用中でないか確認してください。",
}
_DEVICE_IN_USE = _PORTAUDIO[-9985]

GPU_MODEL_REQUIRED = "AMD・Intel GPUではv2 F0モデルを選択してください。"
GPU_OUT_OF_MEMORY = "GPUメモリが不足しています。GPUを使う他のアプリを閉じてから、もう一度試してください。"

FILE_ACCESS_DENIED = "ファイルへのアクセス権限がありません"
FILE_IN_USE = "他のプログラムがファイルを使用中です"
FILE_NOT_FOUND = "ファイルが見つかりません"
FILE_IO_FAILED = "ファイルを読み書きできませんでした"
DISK_FULL = "ディスクの空き容量が不足しています。"

_WINDOWS_SHARING_VIOLATION = (32, 33)


def portaudio_code(exc):
    """PaErrorCode of a sounddevice.PortAudioError, or None."""
    args = getattr(exc, "args", ())
    if len(args) >= 2 and isinstance(args[1], int) and not isinstance(args[1], bool):
        return args[1]
    match = re.search(r"PaErrorCode (-?\d+)", str(exc))
    return int(match.group(1)) if match else None


def is_portaudio_error(exc):
    return type(exc).__name__ == "PortAudioError" or portaudio_code(exc) is not None


def audio_error_text(exc):
    """Message for any failure while opening or checking an audio stream."""
    code = portaudio_code(exc)
    detail = (str(exc) + " " + repr(getattr(exc, "args", ()))).upper()
    if code == -9999 and "DEVICE_IN_USE" in detail:
        return _DEVICE_IN_USE
    return _PORTAUDIO.get(code, AUDIO_OPEN_FAILED)


def _is_gpu_out_of_memory(exc):
    return type(exc).__name__ == "OutOfMemoryError" or "CUDA out of memory" in str(exc)


def file_error_text(exc):
    """Message for an OSError raised by the operating system, or None."""
    if not isinstance(exc, OSError):
        return None
    winerror = getattr(exc, "winerror", None)
    if exc.errno is None and winerror is None:
        return None
    if winerror in _WINDOWS_SHARING_VIOLATION:
        head = FILE_IN_USE
    elif exc.errno == errno.ENOSPC:
        return DISK_FULL
    elif exc.errno in (errno.EACCES, errno.EPERM):
        head = FILE_ACCESS_DENIED
    elif exc.errno == errno.ENOENT:
        head = FILE_NOT_FOUND
    else:
        head = FILE_IO_FAILED
    return head + (": " + str(exc.filename) if exc.filename else "。")


def describe_error(exc):
    """User-facing source text for an exception; app messages pass through."""
    if str(exc) == "ONNX GPU requires a v2 F0 model":
        return GPU_MODEL_REQUIRED
    if is_portaudio_error(exc):
        return audio_error_text(exc)
    if _is_gpu_out_of_memory(exc):
        return GPU_OUT_OF_MEMORY
    text = file_error_text(exc)
    return text if text is not None else str(exc)


def catalog_sources():
    """Every Japanese source this module can emit (for catalog coverage tests)."""
    heads = (FILE_ACCESS_DENIED, FILE_IN_USE, FILE_NOT_FOUND, FILE_IO_FAILED)
    return ({AUDIO_OPEN_FAILED, GPU_OUT_OF_MEMORY, DISK_FULL, GPU_MODEL_REQUIRED} | set(_PORTAUDIO.values())
            | {head + ": " for head in heads} | {head + "。" for head in heads})
