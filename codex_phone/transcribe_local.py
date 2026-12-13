"""Run a local multilingual Whisper model on the bench's 16 kHz PCM recording."""
import argparse
from pathlib import Path
import wave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("audio", type=Path)
    args = parser.parse_args()
    model_path = args.model.expanduser().resolve()
    if not model_path.is_file():
        parser.error("the specified local model file is missing")

    import numpy as np
    from pywhispercpp.model import Model

    with wave.open(str(args.audio)) as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16000):
            parser.error("expected 16 kHz mono PCM")
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
    signal = samples.astype(np.float32) / 32768
    recognizer = Model(str(model_path), language="zh", n_threads=4, print_progress=False,
                       print_realtime=False, print_timestamps=False)
    print("".join(segment.text for segment in recognizer.transcribe(signal)).strip())


if __name__ == "__main__":
    main()
