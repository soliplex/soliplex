import hashlib
import pathlib
from unittest import mock

import pytest

from soliplex import upload_hook_examples
from soliplex import upload_hooks

# Stands in for the EICAR signature:  writing the real one to disk would
# have a scanner on the test machine quarantine the file mid-test.
SIGNATURE = b"SOLIPLEX-TEST-SIGNATURE"

# Captured before the fixture below patches it.
REAL_SIGNATURE = upload_hook_examples.EICAR_SIGNATURE


@pytest.fixture(autouse=True)
def fake_signature():
    with mock.patch.object(
        upload_hook_examples,
        "EICAR_SIGNATURE",
        SIGNATURE,
    ):
        yield


def _candidate(path, filename="test.txt", content_type=None):
    return upload_hooks.UploadCandidate(
        kind="room",
        room_id="test-room",
        filename=filename,
        content_type=content_type,
        path=path,
        size_bytes=0,
        sha256="ab" * 32,
        user_claims={},
    )


def test_eicar_signature_is_the_test_file():
    # The published MD5 of the 68-byte EICAR test file:  checks the real
    # signature without writing it anywhere.
    digest = hashlib.md5(REAL_SIGNATURE, usedforsecurity=False).hexdigest()

    assert digest == "44d88612fea8a8f36de82e1278abb02f"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_content, exp_rejected",
    [
        (SIGNATURE, True),
        (SIGNATURE + b"  \r\n", True),
        (SIGNATURE + b" " * (128 - len(SIGNATURE)), True),
        (SIGNATURE + b" " * (129 - len(SIGNATURE)), False),  # too long
        (SIGNATURE + b" trailing text", False),
        (b" " + SIGNATURE, False),
        (b"", False),
        (b"ordinary content", False),
    ],
)
async def test_reject_eicar_test_file(temp_dir, w_content, exp_rejected):
    path = temp_dir / "staged"
    path.write_bytes(w_content)

    found = await upload_hook_examples.reject_eicar_test_file(_candidate(path))

    assert found.rejected is exp_rejected

    if exp_rejected:
        assert found.reason == "EICAR anti-virus test file"
        assert "malware" in found.public_detail


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_filename, exp_rejected",
    [
        ("report.pdf", False),
        ("REPORT.PDF", False),
        ("notes.md", False),
        ("archive.tar.gz", True),
        ("script.exe", True),
        ("no_extension", True),
    ],
)
async def test_allow_extensions(w_filename, exp_rejected):
    candidate = _candidate(pathlib.Path("/staged"), filename=w_filename)

    found = await upload_hook_examples.allow_extensions(
        candidate,
        extensions=[".pdf", ".MD"],
    )

    assert found.rejected is exp_rejected

    if exp_rejected:
        assert found.status_code == 415
        assert found.public_detail.endswith(".md, .pdf")


ELF_HEAD = b"\x7fELF\x02\x01\x01"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_content, w_content_type, exp_reason",
    [
        (b"plain text", None, None),
        (b"plain text", "text/plain; charset=utf-8", None),
        (b"", None, None),
        (b"M", None, None),  # shorter than any magic
        (b"MZ\x90\x00", None, "detected"),
        (ELF_HEAD, None, "detected"),
        (b"\xfe\xed\xfa\xce\x00", None, "detected"),
        (b"\xfe\xed\xfa\xcf\x00", None, "detected"),
        (b"\xce\xfa\xed\xfe\x00", None, "detected"),
        (b"\xcf\xfa\xed\xfe\x00", None, "detected"),
        (b"#!/bin/sh\necho hi\n", None, "detected"),
        # Lying about the type does not get an executable through
        (b"MZ\x90\x00", "text/plain", "detected"),
        # Declared as executable, whatever the content
        (b"plain text", "application/x-msdownload", "declared"),
        (b"plain text", "Application/X-MSDownload; foo=bar", "declared"),
    ],
)
async def test_reject_mime_types_w_default(
    temp_dir,
    w_content,
    w_content_type,
    exp_reason,
):
    path = temp_dir / "staged"
    path.write_bytes(w_content)
    candidate = _candidate(path, content_type=w_content_type)

    found = await upload_hook_examples.reject_mime_types(candidate)

    if exp_reason is None:
        assert not found.rejected
    else:
        assert found.rejected
        assert found.reason.startswith(f"{exp_reason} MIME type not allowed")
        assert found.status_code == 415
        assert found.public_detail == "Upload rejected: file type not allowed"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_content, w_content_type, exp_reason",
    [
        (b"plain text", "application/zip", None),
        (b"plain text", "Text/HTML", "declared"),
        (ELF_HEAD, None, "detected"),
        (b"MZ\x90\x00", None, None),  # PE not in the custom list
        (b"MZ\x90\x00", "application/x-msdownload", None),
    ],
)
async def test_reject_mime_types_w_mime_types(
    temp_dir,
    w_content,
    w_content_type,
    exp_reason,
):
    path = temp_dir / "staged"
    path.write_bytes(w_content)
    candidate = _candidate(path, content_type=w_content_type)

    found = await upload_hook_examples.reject_mime_types(
        candidate,
        mime_types=["text/html; charset=utf-8", "APPLICATION/X-ELF"],
    )

    if exp_reason is None:
        assert not found.rejected
    else:
        assert found.rejected
        assert found.reason.startswith(f"{exp_reason} MIME type not allowed")


def test_executable_magic_types_are_blocked_by_default():
    for _, mime_type in upload_hook_examples.EXECUTABLE_MAGIC:
        assert mime_type in upload_hook_examples.EXECUTABLE_MIME_TYPES
