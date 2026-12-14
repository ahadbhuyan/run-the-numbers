import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


@pytest.fixture
def fake_lib(tmp_path, monkeypatch):
    """A sound library with one file, 'boom' (3 s, peak 0.1 s, loudest 0.4 s at -10 LUFS, true peak -2 dBTP),
    so sound tests don't run ffmpeg or HyperFrames."""
    import sfx
    (tmp_path / "boom.mp3").write_bytes(b"x")
    monkeypatch.setattr(sfx, "LIB", tmp_path)
    monkeypatch.setattr(sfx, "measure", lambda name: {"peak": 0.1, "momentary_max": -10.0, "true_peak": -2.0,
                                                      "duration": 3.0} if (tmp_path / f"{name}.mp3").exists()
                        else sfx.path_of(name))
    return tmp_path
