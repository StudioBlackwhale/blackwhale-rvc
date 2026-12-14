"""Per-endpoint WASAPI shared-mode rate conversion, negotiated before streaming."""

import logging


_log = logging.getLogger("newrvcv2.realtime")


def _auto_convert_settings(sd):
    # sounddevice >= 0.4.7 exposes the flag directly. Both bundled 0.4.6
    # runtimes use PortAudio 19.7, which supports it but lacks the keyword.
    try:
        return sd.WasapiSettings(auto_convert=True)
    except TypeError:
        if getattr(sd, "__version__", "") != "0.4.6" or sd.get_portaudio_version()[0] < 0x130700:
            return None
        settings = sd.WasapiSettings()
        settings._streaminfo.flags |= 1 << 6  # paWinWasapiAutoConvert in pa_win_wasapi.h
        return settings


def check_endpoint(sd, direction, device, channels, samplerate, *, allow_conversion):
    """Return the extra settings used by the successful format probe, or None."""
    check = sd.check_input_settings if direction == "input" else sd.check_output_settings
    args = dict(device=device, channels=channels, dtype="float32", samplerate=samplerate)
    try:
        check(**args)
        return None
    except Exception as exc:
        # The system converter can also remix channels. Never request it in
        # response to a channel error, a missing device or an access failure.
        if (not allow_conversion or not isinstance(exc, getattr(sd, "PortAudioError", ()))
                or len(exc.args) < 2 or exc.args[1] != -9997):
            raise
        info = sd.query_devices(device, direction)
        host = sd.query_hostapis(info["hostapi"])["name"]
        mix_rate = int(round(info["default_samplerate"]))
        if "WASAPI" not in host or mix_rate <= 0 or mix_rate == samplerate:
            raise
        extra = _auto_convert_settings(sd)
        if extra is None:
            raise
    # Outside the except block so a second error cannot inherit the first
    # paInvalidSampleRate as context and trigger an unrelated engine retry.
    check(**args, extra_settings=extra)
    _log.info("WASAPI shared conversion: %s device=%s stream=%s Hz mix=%s Hz",
              direction, device, samplerate, mix_rate)
    return extra
