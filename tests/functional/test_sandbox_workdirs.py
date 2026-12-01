import pathlib
import shutil

import pytest
from bubble_sandbox import sandbox as bs_sandbox

from soliplex.config import installation as config_installation
from soliplex.skills import bwrap_sandbox

# 'register_default_routers' mounts the workdir routes only where the
# 'bwrap' probe succeeds.
pytestmark = pytest.mark.skipif(
    not bs_sandbox.is_available(),
    reason="'bwrap' cannot run on this host, so the routes are not mounted",
)

ROOM_ID = "chat"

new_thread_request = {"metadata": {"name": "functest"}}

SNAPSHOT_NAME = f"{bwrap_sandbox.SCRIPT_SNAPSHOT_PREFIX}run-call.py"


def _file_url(room_id, thread_id, filename):
    return f"/api/v1/workdirs/{room_id}/thread/{thread_id}/file/{filename}"


@pytest.fixture(scope="module")
def workdirs_path() -> pathlib.Path:
    ic = config_installation.load_installation(
        pathlib.Path("example/functest_no_llm.yaml")
    )
    result = ic.sandbox_workdirs_path
    result.mkdir(parents=True, exist_ok=True)
    return result


@pytest.fixture
def thread_id(client_no_llm) -> str:
    response = client_no_llm.post(
        f"/api/v1/rooms/{ROOM_ID}/agui",
        json=new_thread_request,
    )
    return response.json()["thread_id"]


@pytest.fixture
def thread_workdir(workdirs_path, thread_id):
    thread_dir = workdirs_path / ROOM_ID / thread_id
    thread_dir.mkdir(parents=True)

    yield ROOM_ID, thread_id, thread_dir

    shutil.rmtree(workdirs_path / ROOM_ID, ignore_errors=True)


def test_get_workdir_file_returns_file_bytes(client_no_llm, thread_workdir):
    room_id, thread_id, thread_dir = thread_workdir
    filename = "result.txt"
    file_bytes = b"hello workdir\n"
    (thread_dir / filename).write_bytes(file_bytes)

    response = client_no_llm.get(_file_url(room_id, thread_id, filename))

    assert response.status_code == 200
    assert response.content == file_bytes
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''result.txt"
    )


def test_get_workdir_lists_files(client_no_llm, thread_workdir):
    room_id, thread_id, thread_dir = thread_workdir
    (thread_dir / "result.txt").write_bytes(b"hello workdir\n")

    response = client_no_llm.get(
        f"/api/v1/workdirs/{room_id}/thread/{thread_id}"
    )

    assert response.status_code == 200
    listing = response.json()
    assert listing["room_id"] == room_id
    assert listing["thread_id"] == thread_id
    assert "run_id" not in listing
    (entry,) = listing["files"]
    assert entry["filename"] == "result.txt"

    download = client_no_llm.get(entry["url"])
    assert download.status_code == 200
    assert download.content == b"hello workdir\n"


def test_get_workdir_file_404_when_file_missing(client_no_llm, thread_workdir):
    room_id, thread_id, _ = thread_workdir

    response = client_no_llm.get(_file_url(room_id, thread_id, "nope.txt"))

    assert response.status_code == 404
    assert response.json()["detail"] == "No workdir file: nope.txt"


def test_get_workdir_file_serves_range(client_no_llm, thread_workdir):
    room_id, thread_id, thread_dir = thread_workdir
    file_bytes = bytes(range(100))
    (thread_dir / "data.bin").write_bytes(file_bytes)

    response = client_no_llm.get(
        _file_url(room_id, thread_id, "data.bin"),
        headers={"range": "bytes=10-19"},
    )

    assert response.status_code == 206
    assert response.content == file_bytes[10:20]
    assert response.headers["content-range"] == "bytes 10-19/100"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_get_workdir_file_refuses_unsatisfiable_range(
    client_no_llm,
    thread_workdir,
):
    room_id, thread_id, thread_dir = thread_workdir
    (thread_dir / "data.bin").write_bytes(bytes(range(100)))

    response = client_no_llm.get(
        _file_url(room_id, thread_id, "data.bin"),
        headers={"range": "bytes=100-"},
    )

    assert response.status_code == 416
    assert response.content == b""
    assert response.headers["content-range"] == "bytes */100"


def test_get_workdir_file_not_modified(client_no_llm, thread_workdir):
    room_id, thread_id, thread_dir = thread_workdir
    (thread_dir / "data.bin").write_bytes(bytes(range(100)))
    url = _file_url(room_id, thread_id, "data.bin")
    etag = client_no_llm.get(url).headers["etag"]

    response = client_no_llm.get(
        url,
        headers={"if-none-match": etag, "range": "bytes=0-9"},
    )

    assert response.status_code == 304
    assert response.content == b""
    assert response.headers["etag"] == etag


@pytest.mark.parametrize(
    "w_filename",
    [
        "nope.txt",
        "link.txt",
        # 'O_NOFOLLOW' on the final component alone would follow 'evil'.
        "evil/secret.txt",
        SNAPSHOT_NAME,
        f"sub/{SNAPSHOT_NAME}",
    ],
)
def test_get_workdir_file_404_w_range(
    client_no_llm,
    thread_workdir,
    tmp_path,
    w_filename,
):
    room_id, thread_id, thread_dir = thread_workdir
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret\n")
    (thread_dir / "link.txt").symlink_to(outside / "secret.txt")
    (thread_dir / "evil").symlink_to(outside)
    (thread_dir / SNAPSHOT_NAME).write_text("print(1)\n")
    (thread_dir / "sub").mkdir()
    (thread_dir / "sub" / SNAPSHOT_NAME).write_text("print(1)\n")

    response = client_no_llm.get(
        _file_url(room_id, thread_id, w_filename),
        headers={"range": "bytes=0-3"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"No workdir file: {w_filename}"


def test_get_workdir_lists_and_serves_nested_files(
    client_no_llm,
    thread_workdir,
):
    room_id, thread_id, thread_dir = thread_workdir
    (thread_dir / "reports").mkdir()
    (thread_dir / "reports" / "summary.txt").write_bytes(b"summary\n")

    response = client_no_llm.get(
        f"/api/v1/workdirs/{room_id}/thread/{thread_id}"
    )

    assert response.status_code == 200
    (entry,) = response.json()["files"]
    assert entry["filename"] == "reports/summary.txt"

    download = client_no_llm.get(entry["url"])
    assert download.status_code == 200
    assert download.content == b"summary\n"
