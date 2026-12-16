import asyncio
import hashlib
import io
import logging
import stat
import zipfile
from unittest import mock

import pytest
import pytest_asyncio
from sqlalchemy import event as sqla_event
from sqlalchemy import sql as sqla_sql
from sqlalchemy.ext import asyncio as sqla_asyncio

from soliplex import authz
from soliplex import loggers
from soliplex import skillkit_store
from soliplex.authz import persistence as authz_persistence
from soliplex.authz import schema as authz_schema
from soliplex.config import installation as config_installation
from soliplex.skillkit import bundle
from soliplex.skillkit import limits

EMAIL = "alice@example.com"
TOKEN = {"email": EMAIL}
SKILL_MD = "---\nname: demo\ndescription: Demo.\nversion: {version}\n---\n"
TOOL = 'def main() -> int:\n    """Do."""\n    return 1\n'


def _zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            # 'ZipInfo(name)' turns '\\' into '/' on Windows.
            info = zipfile.ZipInfo(name)
            info.filename = name
            archive.writestr(info, data)
    return buffer.getvalue()


def _skill_zip(version="1.0.0", tool=TOOL):
    return _zip(
        {
            "SKILL.md": SKILL_MD.format(version=version),
            "scripts/": "",
            "scripts/tool.py": tool,
        }
    )


async def _allow(name, has_versions):
    pass


def test_versions_sorted_numerically(tmp_path):
    for version in ("1.10.0", "1.2.0", "1.9.3"):
        (tmp_path / "demo" / version).mkdir(parents=True)
    (tmp_path / "demo" / ".partial").mkdir()

    assert skillkit_store.versions(tmp_path, "demo") == [
        "1.2.0",
        "1.9.3",
        "1.10.0",
    ]


def test_versions_unknown_name(tmp_path):
    assert skillkit_store.versions(tmp_path, "demo") == []


def test_bundle_path(tmp_path):
    found = skillkit_store.bundle_path(tmp_path, "demo", "1.0.0")

    assert found == tmp_path / "demo" / "1.0.0"


@pytest.mark.asyncio
async def test_add(tmp_path):
    data = _skill_zip()
    claim = mock.AsyncMock()

    published = await skillkit_store.add(tmp_path, data, claim)

    assert published == skillkit_store.Published(
        name="demo",
        version="1.0.0",
        sha256=hashlib.sha256(data).hexdigest(),
    )
    claim.assert_awaited_once_with("demo", False)
    target = tmp_path / "demo" / "1.0.0"
    assert (target / "scripts" / "tool.py").read_text() == TOOL
    assert sorted(path.name for path in tmp_path.iterdir()) == ["demo"]


@pytest.mark.asyncio
async def test_add_skips_directory_entries(tmp_path):
    directories = {
        f"resources/{index}/": "" for index in range(limits.MAX_ARCHIVE_FILES)
    }
    data = _zip(directories | {"SKILL.md": SKILL_MD.format(version="1.0.0")})

    await skillkit_store.add(tmp_path, data, _allow)

    target = tmp_path / "demo" / "1.0.0"
    assert sorted(path.name for path in target.iterdir()) == ["SKILL.md"]


@pytest.mark.asyncio
async def test_add_next_version_has_versions(tmp_path):
    await skillkit_store.add(tmp_path, _skill_zip("1.0.0"), _allow)
    claim = mock.AsyncMock()

    await skillkit_store.add(tmp_path, _skill_zip("1.1.0"), claim)

    claim.assert_awaited_once_with("demo", True)
    assert skillkit_store.versions(tmp_path, "demo") == ["1.0.0", "1.1.0"]


@pytest.mark.asyncio
async def test_add_existing_version(tmp_path):
    await skillkit_store.add(tmp_path, _skill_zip(), _allow)

    with pytest.raises(skillkit_store.VersionExists):
        await skillkit_store.add(tmp_path, _skill_zip(), _allow)

    assert sorted(path.name for path in tmp_path.iterdir()) == ["demo"]


@pytest.mark.asyncio
async def test_add_refused_by_claim(tmp_path):
    claim = mock.AsyncMock(side_effect=authz.SkillNameNotYours("demo"))

    with pytest.raises(authz.SkillNameNotYours):
        await skillkit_store.add(tmp_path, _skill_zip(), claim)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_add_refuses_bundle_failing_type_check(tmp_path):
    tool = 'def main() -> int:\n    """Do."""\n    return "a"\n'
    claim = mock.AsyncMock()

    with pytest.raises(bundle.BundleError) as exc_info:
        await skillkit_store.add(tmp_path, _skill_zip(tool=tool), claim)

    [failure] = exc_info.value.failures
    assert "error[invalid-return-type]" in failure
    claim.assert_not_awaited()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_add_refuses_bundle_failing_load(tmp_path):
    data = _zip({"SKILL.md": "no frontmatter"})

    with pytest.raises(bundle.BundleError) as exc_info:
        await skillkit_store.add(tmp_path, data, _allow)

    assert exc_info.value.failures == [
        "SKILL.md: must start with '---' frontmatter"
    ]


def _symlink_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("resources/link.md")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "../../etc/passwd")
    return buffer.getvalue()


def _many_files_zip():
    return _zip(
        {
            f"resources/{index}.md": "x"
            for index in range(limits.MAX_ARCHIVE_FILES + 1)
        }
    )


def _patch_headers(field, value):
    """Set 'field' of the local and central header of a one-entry zip."""
    data = bytearray(_zip({"SKILL.md": "x"}))
    local = data.index(b"PK\x03\x04") + {"flags": 6, "method": 8}[field]
    central = data.index(b"PK\x01\x02") + {"flags": 8, "method": 10}[field]
    data[local : local + 2] = value.to_bytes(2, "little")
    data[central : central + 2] = value.to_bytes(2, "little")
    return bytes(data)


def _large_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("resources/a.md", b"x" * limits.MAX_UNPACKED_BYTES)
        archive.writestr("resources/b.md", b"x")
    return buffer.getvalue()


def _duplicate_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("SKILL.md", "a")
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr("SKILL.md", "b")
    return buffer.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data, failure",
    [
        (b"not a zip", "archive: not a zip file"),
        (_zip({"/etc/x": "x"}), "/etc/x: absolute path or '..'"),
        (_zip({"C:/x": "x"}), "C:/x: absolute path or '..'"),
        (_zip({"a\\b": "x"}), "a\\b: absolute path or '..'"),
        (
            _zip({"resources/C:x": "x"}),
            "resources/C:x: absolute path or '..'",
        ),
        (
            _zip({"resources/../../x": "x"}),
            "resources/../../x: absolute path or '..'",
        ),
        (_symlink_zip(), "resources/link.md: symbolic link"),
        (
            _many_files_zip(),
            f"archive: more than {limits.MAX_ARCHIVE_FILES} files",
        ),
        (
            _patch_headers("flags", 0x1),
            "SKILL.md: encrypted or compressed with an unsupported method",
        ),
        (
            _patch_headers("method", 99),
            "SKILL.md: encrypted or compressed with an unsupported method",
        ),
        (
            _zip({"resources/a": "x", "resources/a/b": "y"}),
            "resources/a/b: duplicate or conflicting entry",
        ),
        (
            _large_zip(),
            f"archive: more than {limits.MAX_UNPACKED_BYTES} bytes unpacked",
        ),
        (_duplicate_zip(), "SKILL.md: duplicate or conflicting entry"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
async def test_add_refuses_archive(tmp_path, data, failure):
    claim = mock.AsyncMock()

    with pytest.raises(bundle.BundleError) as exc_info:
        await skillkit_store.add(tmp_path, data, claim)

    assert exc_info.value.failures == [failure]
    claim.assert_not_awaited()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_add_refuses_false_sizes(tmp_path):
    big = limits.MAX_UNPACKED_BYTES.to_bytes(4, "little")
    data = _large_zip().replace(big, (1).to_bytes(4, "little"))

    with pytest.raises(bundle.BundleError) as exc_info:
        await skillkit_store.add(tmp_path, data, _allow)

    assert exc_info.value.failures == ["archive: not a zip file"]
    assert list(tmp_path.iterdir()) == []


# The store and the request's transaction, as the upload endpoint uses them.


@pytest_asyncio.fixture()
async def the_async_session():
    engine = sqla_asyncio.create_async_engine(
        config_installation.ASYNC_MEMORY_ENGINE_URL
    )
    async with engine.begin() as connection:
        await connection.run_sync(authz_schema.Base.metadata.create_all)
    async with sqla_asyncio.AsyncSession(bind=engine) as session:
        yield session
    await engine.dispose()


async def _publish(session, root, data, token):
    policy = authz_persistence.SkillAuthorPolicy(session, {})

    async def claim(name, has_versions):
        await policy.claim_skill_name(token, name, has_versions=has_versions)

    async with session.begin():
        return await skillkit_store.add(root, data, claim)


async def _owners(session):
    query = sqla_sql.select(authz_schema.SkillkitSkill)
    async with session.begin():
        return {
            skill.name: skill.owner_id
            for skill in await session.scalars(query)
        }


async def _add_author(session, json_path):
    async with session.begin():
        author = authz_schema.SkillAuthor(json_path=json_path)
        session.add(author)
        await session.flush()
        return author.id_


@pytest.mark.asyncio
async def test_failed_rename_leaves_no_row_and_retry_succeeds(
    tmp_path, the_async_session
):
    author_id = await _add_author(
        the_async_session, authz.token_field_json_path("email", EMAIL)
    )

    with mock.patch("os.rename", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            await _publish(the_async_session, tmp_path, _skill_zip(), TOKEN)

    assert await _owners(the_async_session) == {}
    assert sorted(path.name for path in tmp_path.iterdir()) == ["demo"]
    assert list((tmp_path / "demo").iterdir()) == []

    await _publish(the_async_session, tmp_path, _skill_zip(), TOKEN)

    assert await _owners(the_async_session) == {"demo": author_id}
    assert skillkit_store.versions(tmp_path, "demo") == ["1.0.0"]


class _CommitFailed(Exception):
    pass


@pytest.mark.asyncio
async def test_failed_commit_leaves_admin_only_name(
    tmp_path, the_async_session
):
    alice = authz.token_field_json_path("email", EMAIL)
    await _add_author(the_async_session, alice)

    def fail(session):
        raise _CommitFailed

    sync_session = the_async_session.sync_session
    sqla_event.listen(sync_session, "before_commit", fail)
    with pytest.raises(_CommitFailed):
        await _publish(the_async_session, tmp_path, _skill_zip("1.0.0"), TOKEN)
    sqla_event.remove(sync_session, "before_commit", fail)

    assert await _owners(the_async_session) == {}
    assert skillkit_store.versions(tmp_path, "demo") == ["1.0.0"]
    with pytest.raises(authz.SkillNameNotYours):
        await _publish(the_async_session, tmp_path, _skill_zip("1.1.0"), TOKEN)

    async with the_async_session.begin():
        the_async_session.add(authz_schema.AdminUser(json_path=alice))
    await _publish(the_async_session, tmp_path, _skill_zip("1.1.0"), TOKEN)

    assert await _owners(the_async_session) == {}
    assert skillkit_store.versions(tmp_path, "demo") == ["1.0.0", "1.1.0"]


@pytest.mark.asyncio
async def test_two_first_publishes_of_one_name(tmp_path):
    engine = sqla_asyncio.create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'authz.db'}"
    )
    async with engine.begin() as connection:
        await connection.run_sync(authz_schema.Base.metadata.create_all)
    bob = {"email": "bob@example.com"}
    async with sqla_asyncio.AsyncSession(bind=engine) as session:
        await _add_author(session, authz.token_field_json_path("email", EMAIL))
        await _add_author(
            session, authz.token_field_json_path("email", bob["email"])
        )
    second_flushing = asyncio.Event()

    async with (
        sqla_asyncio.AsyncSession(bind=engine) as first,
        sqla_asyncio.AsyncSession(bind=engine) as second,
    ):
        sqla_event.listen(
            second.sync_session,
            "before_flush",
            lambda *args: second_flushing.set(),
        )

        async def claim(session, token):
            policy = authz_persistence.SkillAuthorPolicy(session, {})
            await policy.claim_skill_name(token, "demo", has_versions=False)

        async def second_claim():
            async with second.begin():
                await claim(second, bob)

        async with first.begin():
            await claim(first, TOKEN)
            racing = asyncio.create_task(second_claim())
            await second_flushing.wait()

        with pytest.raises(authz.SkillNameTaken):
            await racing
        assert await _owners(first) == {"demo": 1}
    await engine.dispose()


# Version resolution for rooms.

GRANT = "https://api.example.com/"


def _publish_dir(root, version, network=(), name="demo"):
    path = root / name / version
    (path / "scripts").mkdir(parents=True)
    lines = [f"  - {prefix}" for prefix in network]
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Demo {version}.\n"
        f"version: {version}\nnetwork:\n" + "\n".join(lines) + "\n---\n",
        encoding="utf-8",
    )
    (path / "scripts" / "tool.py").write_text(TOOL, encoding="utf-8")


def _break(root, version):
    (root / "demo" / version / "SKILL.md").write_text("broken")


@pytest.mark.parametrize(
    "pin, versions_kw, broken, allow, reason, selected, held_back, unreadable",
    [
        (None, {}, (), [GRANT], "skill_missing", None, [], []),
        (
            None,
            {"1.0.0": [GRANT], "1.1.0": [GRANT]},
            (),
            [GRANT],
            "selected",
            "1.1.0",
            [],
            [],
        ),
        (
            None,
            {"1.0.0": [], "1.1.0": [GRANT], "1.2.0": ["https://other.com/"]},
            ("1.3.0",),
            [GRANT],
            "selected",
            "1.1.0",
            ["1.2.0"],
            ["1.3.0"],
        ),
        (
            None,
            {"1.0.0": [GRANT]},
            ("1.1.0",),
            [],
            "none_granted",
            None,
            ["1.0.0"],
            ["1.1.0"],
        ),
        (None, {}, ("1.0.0",), [GRANT], "none_readable", None, [], ["1.0.0"]),
        (
            "1.0.0",
            {"1.0.0": [GRANT], "1.1.0": [GRANT]},
            (),
            [GRANT],
            "selected",
            "1.0.0",
            [],
            [],
        ),
        (
            "2.0.0",
            {"1.0.0": [GRANT]},
            (),
            [GRANT],
            "pin_missing",
            None,
            [],
            [],
        ),
        (
            "1.0.0",
            {},
            ("1.0.0",),
            [GRANT],
            "pin_unreadable",
            None,
            [],
            ["1.0.0"],
        ),
        (
            "1.0.0",
            {"1.0.0": [GRANT]},
            (),
            [],
            "pin_not_granted",
            None,
            ["1.0.0"],
            [],
        ),
    ],
)
def test_resolve(
    tmp_path,
    pin,
    versions_kw,
    broken,
    allow,
    reason,
    selected,
    held_back,
    unreadable,
):
    for version, network in versions_kw.items():
        _publish_dir(tmp_path, version, network)
    for version in broken:
        _publish_dir(tmp_path, version)
        _break(tmp_path, version)

    found = skillkit_store.resolve(tmp_path, "demo", pin, allow)

    assert found.reason == reason
    assert (found.skill and found.skill.version) == selected
    assert found.held_back == held_back
    assert found.unreadable == unreadable


def test_resolve_caches_versions(tmp_path):
    _publish_dir(tmp_path, "1.0.0", [GRANT])
    first = skillkit_store.resolve(tmp_path, "demo", None, [GRANT])
    _break(tmp_path, "1.0.0")

    second = skillkit_store.resolve(tmp_path, "demo", None, [GRANT])

    assert second.skill is first.skill


def test_resolve_logs_unreadable_version(tmp_path, caplog):
    _publish_dir(tmp_path, "1.0.0")
    _break(tmp_path, "1.0.0")
    caplog.set_level(logging.WARNING, logger=loggers.SKILLKIT_LOGGER_NAME)

    skillkit_store.resolve(tmp_path, "demo", None, [GRANT])

    [record] = caplog.records
    assert record.msg == loggers.SKILLKIT_VERSION_UNREADABLE
    assert record.skill_version == "1.0.0"
    assert record.failures == ["SKILL.md: must start with '---' frontmatter"]


def test_resolve_skips_version_on_os_error(tmp_path, caplog):
    _publish_dir(tmp_path, "1.0.0", [GRANT])
    _publish_dir(tmp_path, "1.1.0", [GRANT])
    newest = skillkit_store.bundle_path(tmp_path, "demo", "1.1.0")
    load_bundle = bundle.load_bundle

    def refuse_newest(path):
        if path == newest:
            raise PermissionError(13, "Permission denied", str(path))
        return load_bundle(path)

    caplog.set_level(logging.WARNING, logger=loggers.SKILLKIT_LOGGER_NAME)

    with mock.patch.object(bundle, "load_bundle", refuse_newest):
        found = [
            skillkit_store.resolve(tmp_path, "demo", None, [GRANT])
            for _ in range(2)
        ]
    recovered = skillkit_store.resolve(tmp_path, "demo", None, [GRANT])

    for resolution in found:
        assert resolution.skill is not None
        assert resolution.skill.version == "1.0.0"
    assert found[0].unreadable == ["1.1.0"]
    [record] = caplog.records
    assert record.msg == loggers.SKILLKIT_VERSION_UNREADABLE
    assert record.skill_version == "1.1.0"
    assert "Permission denied" in record.failures[0]
    assert recovered.skill is not None
    assert recovered.skill.version == "1.1.0"


def test_resolve_w_unreadable_skill_directory(tmp_path):
    (tmp_path / "demo").write_text("not a directory", encoding="utf-8")

    resolution = skillkit_store.resolve(tmp_path, "demo", None, [GRANT])

    assert resolution == skillkit_store.Resolution(
        None, "skill_unreadable", [], []
    )
