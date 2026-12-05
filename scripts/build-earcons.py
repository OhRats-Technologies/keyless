"""Write the synthesized earcons as WAVs for the web UI (same samples the engine plays)."""
import wave
from pathlib import Path

import numpy as np

from keyless.voice.earcons import SAMPLE_RATE, Earcon, render

out = Path(__file__).resolve().parents[1] / "src/keyless/web/static"
for kind, name in ((Earcon.START, "press"), (Earcon.STOP, "release")):
    pcm = (render(kind) * 0.5 * 32767).astype(np.int16)
    with wave.open(str(out / f"earcon-{name}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())
