"""Rebuild tests/fixtures/voice_20s.wav: a stand-in narration made with macOS `say`.

Each phrase is rendered separately and joined with 0.8 s of silence, so the exact
start time of every phrase is known (saved to voice_20s.json). Swap in a real
recording later by replacing the wav and the onsets.
Run: .venv/bin/python tests/fixtures/build_voice_fixture.py
"""
import json
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
PHRASES = [
    ("If Earth suddenly stopped spinning, everything would keep moving east.",
     "If Earth suddenly stopped spinning, everything would keep moving east."),
    ("At the equator, that means 1,040 miles per hour.", "At the equator, that means 1,040 mph."),
    ("Even in Chicago, you would fly at 775 miles per hour.", "Even in Chicago, you would fly at 775 mph."),
    ("That is faster than a jet airliner.", "That is faster than a jet airliner."),
]
GAP = 0.8
RATE = 16000


def main():
    tmp = Path(tempfile.mkdtemp())
    parts, onsets, t = [], [], 0.0
    silence = tmp / "gap.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono",
                    "-t", str(GAP), str(silence)], check=True)
    for k, (spoken, _) in enumerate(PHRASES):
        aiff, wav = tmp / f"p{k}.aiff", tmp / f"p{k}.wav"
        subprocess.run(["say", "-v", "Samantha", "-o", str(aiff), spoken], check=True)
        # trim leading silence so the phrase onset is the file start
        subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(aiff), "-ar", str(RATE), "-ac", "1",
                        "-af", "silenceremove=start_periods=1:start_threshold=-45dB", str(wav)], check=True)
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                    "csv=p=0", str(wav)], capture_output=True, text=True, check=True).stdout)
        onsets.append(round(t, 3))
        parts += [wav, silence]
        t += dur + GAP
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-ar", str(RATE), "-ac", "1", str(HERE / "voice_20s.wav")], check=True)
    (HERE / "voice_20s.md").write_text("\n".join(s for _, s in PHRASES) + "\n")
    (HERE / "voice_20s.json").write_text(json.dumps({"onsets": onsets, "duration": round(t, 2)}, indent=1))
    print(f"voice_20s.wav: {t:.1f} s, onsets {onsets}")


if __name__ == "__main__":
    main()
