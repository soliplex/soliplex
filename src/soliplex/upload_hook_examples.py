"""Example upload hooks

Small, dependency-free hooks:  a starting point for writing your own (see
'soliplex.upload_hooks'), and a way to check that a deployment's upload
hooks are wired up, without a real scanner.

Reference them by dotted name under 'upload_hooks' in 'installation.yaml':

    upload_hooks:
      hooks:
        - name: eicar
          hook: soliplex.upload_hook_examples.reject_eicar_test_file
        - name: extensions
          hook: soliplex.upload_hook_examples.allow_extensions
          applies_to: room
          extra_params:
            extensions: [".pdf", ".md", ".txt"]
        - name: executables
          hook: soliplex.upload_hook_examples.reject_mime_types
"""

import pathlib

import anyio

from soliplex import upload_hooks

# The EICAR anti-virus test file (https://www.eicar.org/download-anti-
# malware-testfile/), split so that no file of ours holds it whole:  a
# scanner on a developer's machine would otherwise quarantine the source.
EICAR_SIGNATURE = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$"
    + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)

# The test file is the signature, optionally followed by whitespace, in at
# most this many bytes.
EICAR_MAX_BYTES = 128


def _is_eicar_test_file(path: pathlib.Path) -> bool:
    with path.open("rb") as stream:
        head = stream.read(EICAR_MAX_BYTES + 1)

    return (
        len(head) <= EICAR_MAX_BYTES
        and head.startswith(EICAR_SIGNATURE)
        and not head[len(EICAR_SIGNATURE) :].strip()
    )


async def reject_eicar_test_file(
    candidate: upload_hooks.UploadCandidate,
) -> upload_hooks.UploadVerdict:
    """Reject the EICAR anti-virus test file

    Upload the test file to check that a rejection reaches the client and
    the audit log, and that nothing is stored.  Reads at most 129 bytes.
    """
    if await anyio.to_thread.run_sync(_is_eicar_test_file, candidate.path):
        return upload_hooks.UploadVerdict.reject(
            "EICAR anti-virus test file",
            public_detail="Upload rejected: file failed a malware check",
        )

    return upload_hooks.UploadVerdict.accept()


async def allow_extensions(
    candidate: upload_hooks.UploadCandidate,
    *,
    extensions: list[str],
) -> upload_hooks.UploadVerdict:
    """Reject a file whose name does not end in one of 'extensions'

    Compared case-insensitively, each with its leading '.'.  The name is
    the client's:  this is a policy check, not a content check.
    """
    allowed = {extension.lower() for extension in extensions}
    suffix = pathlib.PurePath(candidate.filename).suffix.lower()

    if suffix not in allowed:
        listed = ", ".join(sorted(allowed))
        return upload_hooks.UploadVerdict.reject(
            f"extension not allowed: {suffix!r}",
            public_detail=f"Upload rejected: allowed file types: {listed}",
            status_code=415,
        )

    return upload_hooks.UploadVerdict.accept()


# MIME types an executable is declared, or detected, as.  Several names
# are in use for each format:  browsers mostly take the type from the
# operating system's registry of file extensions.
EXECUTABLE_MIME_TYPES = frozenset(
    {
        "application/vnd.microsoft.portable-executable",
        "application/x-msdownload",
        "application/x-msdos-program",
        "application/x-dosexec",
        "application/x-ms-installer",
        "application/x-msi",
        "application/x-executable",
        "application/x-elf",
        "application/x-sharedlib",
        "application/x-mach-binary",
        "application/x-sh",
        "application/x-shellscript",
        "text/x-shellscript",
    }
)

# Leading bytes ("magic numbers") of executable formats, and the MIME type
# each is detected as.
EXECUTABLE_MAGIC = (
    (b"MZ", "application/vnd.microsoft.portable-executable"),  # PE / DOS
    (b"\x7fELF", "application/x-elf"),
    (b"\xfe\xed\xfa\xce", "application/x-mach-binary"),  # 32-bit BE
    (b"\xfe\xed\xfa\xcf", "application/x-mach-binary"),  # 64-bit BE
    (b"\xce\xfa\xed\xfe", "application/x-mach-binary"),  # 32-bit LE
    (b"\xcf\xfa\xed\xfe", "application/x-mach-binary"),  # 64-bit LE
    (b"#!", "text/x-shellscript"),  # any script with an interpreter line
)

EXECUTABLE_MAGIC_MAX_BYTES = max(len(magic) for magic, _ in EXECUTABLE_MAGIC)


def _detect_executable_mime_type(path: pathlib.Path) -> str | None:
    with path.open("rb") as stream:
        head = stream.read(EXECUTABLE_MAGIC_MAX_BYTES)

    for magic, mime_type in EXECUTABLE_MAGIC:
        if head.startswith(magic):
            return mime_type

    return None


def _normalize_mime_type(mime_type: str) -> str:
    """Drop any parameters ('; charset=...') and fold case"""
    return mime_type.partition(";")[0].strip().lower()


async def reject_mime_types(
    candidate: upload_hooks.UploadCandidate,
    *,
    mime_types: list[str] | None = None,
) -> upload_hooks.UploadVerdict:
    """Reject a file declared as, or detected as, one of 'mime_types'

    'mime_types' defaults to 'EXECUTABLE_MIME_TYPES'.  Two checks, since the
    client chooses the declared 'Content-Type' and can give any:

    - the declared type, without its parameters, case-insensitively;
    - the type detected from the file's leading bytes, for Windows PE / DOS,
      ELF and Mach-O executables, and scripts starting with '#!'.  Reads at
      most four bytes.

    Detection knows only the formats in 'EXECUTABLE_MAGIC', so a type in
    'mime_types' outside those is caught by its declared type alone.  Not
    a malware check:  an archive holding an executable, or a document with
    macros, passes.
    """
    if mime_types is None:
        blocked = EXECUTABLE_MIME_TYPES
    else:
        blocked = {_normalize_mime_type(mime_type) for mime_type in mime_types}

    found = None

    if candidate.content_type is not None:
        declared = _normalize_mime_type(candidate.content_type)

        if declared in blocked:
            found = f"declared MIME type not allowed: {declared!r}"

    if found is None:
        detected = await anyio.to_thread.run_sync(
            _detect_executable_mime_type,
            candidate.path,
        )

        if detected in blocked:
            found = f"detected MIME type not allowed: {detected!r}"

    if found is not None:
        return upload_hooks.UploadVerdict.reject(
            found,
            public_detail="Upload rejected: file type not allowed",
            status_code=415,
        )

    return upload_hooks.UploadVerdict.accept()
