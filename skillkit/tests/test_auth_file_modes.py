import stat

from soliplex.skillkit import auth
from tests import _platform

pytestmark = _platform.requires_posix_file_modes


def test_save_owner_only(tmp_path, monkeypatch):
    path = tmp_path / "credentials.json"
    monkeypatch.setattr(auth, "credentials_path", lambda: path)

    auth.save(
        "https://soliplex.example.com", auth.Credentials("c", "t", None, None)
    )

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
