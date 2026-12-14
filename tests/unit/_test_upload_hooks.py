"""Upload hooks for tests, importable by dotted name"""

import anyio

from soliplex import upload_hooks


async def accept_hook(candidate):
    return upload_hooks.UploadVerdict.accept()


async def none_hook(candidate):
    return None


async def reject_hook(candidate):
    return upload_hooks.UploadVerdict.reject(
        "test rejection",
        public_detail="Rejected for testing",
    )


class ScannerDown(ConnectionRefusedError):
    pass


async def raising_hook(candidate):
    raise ScannerDown()


async def bad_return_hook(candidate):
    return {"verdict": "accept"}


async def slow_hook(candidate):
    await anyio.sleep(10)


async def w_extra_params_hook(candidate, *, token, **extra):
    if token != "expected":
        return upload_hooks.UploadVerdict.reject(f"bad token: {token!r}")


async def w_iconfig_hook(candidate, *, installation_config):
    if installation_config is None:
        return upload_hooks.UploadVerdict.reject("no installation config")


not_callable = "not a hook"
