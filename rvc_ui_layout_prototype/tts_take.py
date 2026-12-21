"""One session-only Chatterbox take. Only an explicit export creates a user file."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory, mkstemp


class SpeechTake:
    def __init__(self):
        self._folder = TemporaryDirectory(prefix='tts-take-', ignore_cleanup_errors=True)
        self.path = Path(self._folder.name) / 'speech.wav'

    def close(self):
        self._folder.cleanup()

    def export(self, destination):
        """Convert the float original to a broadly playable WAV without clipping or normalizing quiet takes."""
        import numpy as np
        import soundfile as sf

        with sf.SoundFile(self.path) as source:
            if not len(source) or source.channels != 1:
                raise ValueError('Invalid mono speech')
            peak = 0.
            for data in source.blocks(blocksize=65536, dtype='float32'):
                if not np.isfinite(data).all():
                    raise ValueError('Invalid samples')
                peak = max(float(np.max(np.abs(data))), peak)
            source.seek(0)
            scale = 1. if peak <= 32767 / 32768 else (32767 / 32768) / peak
            target = Path(destination)
            fd, temp = mkstemp(prefix='.tts-', suffix='.wav', dir=target.parent)
            try:
                os.close(fd)
                with sf.SoundFile(temp, 'w', source.samplerate, 1, format='WAV', subtype='PCM_16') as out:
                    for data in source.blocks(blocksize=65536, dtype='float32'):
                        out.write(data * scale)
                if sf.info(temp).frames != len(source):
                    raise OSError('Incomplete WAV')
                # Only publish a complete file, never replace a concurrent save.
                if os.name == 'nt':
                    os.rename(temp, target)
                else:
                    os.link(temp, target)
            finally:
                Path(temp).unlink(missing_ok=True)
