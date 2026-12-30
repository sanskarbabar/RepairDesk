"""Local speech recognition and English translation with Whisper."""
import sys
import threading
from io import BytesIO
from pathlib import Path

LANGUAGES = ("auto", "mr", "hi", "ta", "te", "en")
MAX_SECONDS = 75  # The phone stops recording at 60 seconds.
RATE = 16000


class VoiceError(ValueError):
    """A problem with the recording that the resident can act on."""


def container(data):
    """Recognize the formats phones record, so FFmpeg never guesses at arbitrary files."""
    if data.startswith(b"\x1aE\xdf\xa3"):
        return "matroska"
    if data.startswith(b"OggS"):
        return "ogg"
    if data[4:8] == b"ftyp":
        return "mp4"
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "wav"
    raise VoiceError("This recording format is not supported. Please type the issue.")


def load_libraries():
    local = str(Path(__file__).resolve().parent.parent / ".voice_deps")
    if local not in sys.path:
        sys.path.insert(0, local)


def decode(data):
    """Decode to 16 kHz mono, stopping early so a small file cannot expand into hours of audio."""
    kind = container(data)
    load_libraries()
    import av
    import numpy

    chunks, samples = [], 0
    try:
        with av.open(BytesIO(data), format=kind) as media:
            if not media.streams.audio:
                raise VoiceError("No audio was found in the recording.")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)

            def frames():
                for frame in media.decode(media.streams.audio[0]):
                    yield from resampler.resample(frame)
                yield from resampler.resample(None)

            for frame in frames():
                chunks.append(frame.to_ndarray().reshape(-1))
                samples += len(chunks[-1])
                if samples > MAX_SECONDS * RATE:
                    raise VoiceError("Recording is too long. Please record up to one minute.")
    except av.error.FFmpegError as error:
        raise VoiceError("The recording could not be read. Try recording again.") from error
    if not samples:
        raise VoiceError("The recording is empty.")
    return numpy.concatenate(chunks).astype(numpy.float32) / 32768


class Whisper:
    """Load the model on first use and process one recording at a time."""
    def __init__(self):
        self.lock = threading.Lock()
        self.model = None

    def load(self):
        load_libraries()
        from faster_whisper import WhisperModel
        root = Path(__file__).resolve().parent.parent
        path = root / ".voice_model_large"
        if not (path / "model.bin").is_file():
            path = root / ".voice_model"
        return WhisperModel(str(path), device="cpu", compute_type="int8", local_files_only=True)

    def __call__(self, data, language):
        """Return what was said, its English version, and the spoken language."""
        audio = decode(data)
        with self.lock:
            if self.model is None:
                self.model = self.load()

            def run(task, spoken):
                segments, info = self.model.transcribe(audio, task=task, beam_size=5, language=spoken, vad_filter=True)
                return " ".join(segment.text.strip() for segment in segments).strip(), info.language

            original, spoken = run("transcribe", None if language == "auto" else language)
            if not original or spoken == "en":
                return original, original, spoken
            return original, run("translate", spoken)[0], spoken
