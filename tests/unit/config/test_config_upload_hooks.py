from unittest import mock

import _test_upload_hooks
import pytest

from soliplex.config import installation as config_installation
from soliplex.config import interpolation as config_interp
from soliplex.config import upload_hooks as config_upload_hooks

PRE_STORE = config_upload_hooks.UploadHookStage.PRE_STORE
POST_STORE = config_upload_hooks.UploadHookStage.POST_STORE
ROOM = config_upload_hooks.UploadKind.ROOM
THREAD = config_upload_hooks.UploadKind.THREAD
REJECT = config_upload_hooks.UploadHookOnError.REJECT
ALLOW = config_upload_hooks.UploadHookOnError.ALLOW

ACCEPT_HOOK_DOTTED = "_test_upload_hooks.accept_hook"
ICONFIG_HOOK_DOTTED = "_test_upload_hooks.w_iconfig_hook"


def test_uploadhookconfig_defaults():
    found = config_upload_hooks.UploadHookConfig(
        name="test",
        hook=_test_upload_hooks.accept_hook,
    )

    assert found.stage is PRE_STORE
    assert found.applies_to == (ROOM, THREAD)
    assert found.timeout is None
    assert found.on_error is REJECT
    assert found.extra_params == {}
    assert found._installation_config is None


def test_uploadhookconfig_coerces_strings():
    found = config_upload_hooks.UploadHookConfig(
        name="test",
        hook=_test_upload_hooks.accept_hook,
        stage="post_store",
        applies_to=("thread", "thread"),
        on_error="allow",
    )

    assert found.stage is POST_STORE
    assert found.applies_to == (THREAD,)
    assert found.on_error is ALLOW


@pytest.mark.parametrize(
    "w_kwargs, exp_exc",
    [
        (
            {"hook": _test_upload_hooks.not_callable},
            config_upload_hooks.UploadHookNotCallable,
        ),
        ({"stage": "nonesuch"}, ValueError),
        ({"on_error": "nonesuch"}, ValueError),
        ({"applies_to": ("nonesuch",)}, ValueError),
        ({"applies_to": ()}, config_upload_hooks.UploadHookAppliesToEmpty),
        ({"timeout": 0}, config_upload_hooks.UploadHookTimeoutNotPositive),
        ({"timeout": -1}, config_upload_hooks.UploadHookTimeoutNotPositive),
    ],
)
def test_uploadhookconfig_invalid(w_kwargs, exp_exc):
    kwargs = {"name": "test", "hook": _test_upload_hooks.accept_hook}
    kwargs.update(w_kwargs)

    with pytest.raises(exp_exc):
        config_upload_hooks.UploadHookConfig(**kwargs)


@pytest.mark.parametrize(
    "w_yaml, exp_kwargs, exp_yaml",
    [
        (
            {"name": "bare", "hook": ACCEPT_HOOK_DOTTED},
            {},
            {
                "name": "bare",
                "hook": ACCEPT_HOOK_DOTTED,
                "stage": "pre_store",
                "applies_to": ["room", "thread"],
                "on_error": "reject",
            },
        ),
        (
            {
                "name": "full",
                "hook": ACCEPT_HOOK_DOTTED,
                "stage": "post_store",
                "applies_to": "room",
                "timeout": 30,
                "on_error": "allow",
                "extra_params": {"token": "secret:SCANNER_TOKEN"},
            },
            {
                "stage": POST_STORE,
                "applies_to": (ROOM,),
                "timeout": 30,
                "on_error": ALLOW,
                "extra_params": {"token": "secret:SCANNER_TOKEN"},
            },
            {
                "name": "full",
                "hook": ACCEPT_HOOK_DOTTED,
                "stage": "post_store",
                "applies_to": ["room"],
                "timeout": 30,
                "on_error": "allow",
                "extra_params": {"token": "secret:SCANNER_TOKEN"},
            },
        ),
        (
            {
                "name": "list",
                "hook": ACCEPT_HOOK_DOTTED,
                "applies_to": ["thread"],
            },
            {"applies_to": (THREAD,)},
            {
                "name": "list",
                "hook": ACCEPT_HOOK_DOTTED,
                "stage": "pre_store",
                "applies_to": ["thread"],
                "on_error": "reject",
            },
        ),
    ],
)
def test_uploadhookconfig_from_yaml_as_yaml(w_yaml, exp_kwargs, exp_yaml):
    found = config_upload_hooks.UploadHookConfig.from_yaml(dict(w_yaml))

    expected = config_upload_hooks.UploadHookConfig(
        name=w_yaml["name"],
        hook=_test_upload_hooks.accept_hook,
        **exp_kwargs,
    )
    assert found == expected
    assert found.as_yaml == exp_yaml


def test_uploadhookconfig_from_yaml_does_not_modify_input():
    w_yaml = {"name": "test", "hook": ACCEPT_HOOK_DOTTED}

    config_upload_hooks.UploadHookConfig.from_yaml(w_yaml)

    assert w_yaml == {"name": "test", "hook": ACCEPT_HOOK_DOTTED}


def test_uploadhookconfig_from_yaml_bad_dotted_name():
    with pytest.raises(AttributeError):
        config_upload_hooks.UploadHookConfig.from_yaml(
            {"name": "test", "hook": "_test_upload_hooks.nonesuch"},
        )


@pytest.mark.parametrize(
    "w_hook, expected",
    [
        (_test_upload_hooks.accept_hook, False),
        (_test_upload_hooks.w_extra_params_hook, False),
        (_test_upload_hooks.w_iconfig_hook, True),
    ],
)
def test_uploadhookconfig_needs_iconfig(w_hook, expected):
    found = config_upload_hooks.UploadHookConfig(name="test", hook=w_hook)

    assert found.needs_iconfig is expected


def test_uploadhookconfig_extra_params_declares_interpolation():
    spec = config_interp.spec_for(
        config_upload_hooks.UploadHookConfig,
        "extra_params",
    )

    assert spec.kinds is config_interp.MarkerKind.BOTH
    assert spec.shape is config_interp.ValueShape.MAPPING


@pytest.mark.parametrize("w_iconfig", [False, True])
def test_uploadhookconfig_resolved_extra_params(w_iconfig):
    extra_params = {"token": "secret:SCANNER_TOKEN", "count": 3}
    kwargs = {}

    if w_iconfig:
        i_config = mock.create_autospec(
            config_installation.InstallationConfig,
        )
        i_config.interpolate.return_value = "s3cr3t"
        kwargs["_installation_config"] = i_config

    found = config_upload_hooks.UploadHookConfig(
        name="test",
        hook=_test_upload_hooks.accept_hook,
        extra_params=extra_params,
        **kwargs,
    )

    if w_iconfig:
        assert found.resolved_extra_params == {"token": "s3cr3t", "count": 3}
        # Only string values are interpolated.
        i_config.interpolate.assert_called_once_with("secret:SCANNER_TOKEN")
    else:
        assert found.resolved_extra_params == extra_params

    # The stored value keeps its markers.
    assert found.extra_params == extra_params


@pytest.mark.parametrize(
    "w_stage, w_applies_to, stage, kind, expected",
    [
        ("pre_store", ("room", "thread"), PRE_STORE, ROOM, True),
        ("pre_store", ("room", "thread"), PRE_STORE, THREAD, True),
        ("pre_store", ("room", "thread"), POST_STORE, ROOM, False),
        ("post_store", ("room",), POST_STORE, ROOM, True),
        ("post_store", ("room",), POST_STORE, THREAD, False),
    ],
)
def test_uploadhookconfig_applies(
    w_stage,
    w_applies_to,
    stage,
    kind,
    expected,
):
    found = config_upload_hooks.UploadHookConfig(
        name="test",
        hook=_test_upload_hooks.accept_hook,
        stage=w_stage,
        applies_to=w_applies_to,
    )

    assert found.applies(stage, kind) is expected


def _hook(name, **kwargs):
    return config_upload_hooks.UploadHookConfig(
        name=name,
        hook=_test_upload_hooks.accept_hook,
        **kwargs,
    )


def test_uploadhooksconfig_defaults():
    found = config_upload_hooks.UploadHooksConfig()

    assert found.timeout == config_upload_hooks.DEFAULT_UPLOAD_HOOKS_TIMEOUT
    assert found.hooks == []


@pytest.mark.parametrize("w_timeout", [0, -5])
def test_uploadhooksconfig_timeout_not_positive(w_timeout):
    with pytest.raises(config_upload_hooks.UploadHookTimeoutNotPositive):
        config_upload_hooks.UploadHooksConfig(timeout=w_timeout)


def test_uploadhooksconfig_duplicate_names():
    with pytest.raises(
        config_upload_hooks.DuplicateUploadHookName,
        match="'dup'",
    ):
        config_upload_hooks.UploadHooksConfig(
            hooks=[_hook("dup"), _hook("dup", stage="post_store")],
        )


@pytest.mark.parametrize(
    "w_yaml, exp_timeout, exp_names",
    [
        ({}, config_upload_hooks.DEFAULT_UPLOAD_HOOKS_TIMEOUT, []),
        (
            {
                "timeout": 60,
                "hooks": [
                    {"name": "one", "hook": ACCEPT_HOOK_DOTTED},
                    {"name": "two", "hook": ICONFIG_HOOK_DOTTED},
                ],
            },
            60,
            ["one", "two"],
        ),
    ],
)
def test_uploadhooksconfig_from_yaml_as_yaml(w_yaml, exp_timeout, exp_names):
    found = config_upload_hooks.UploadHooksConfig.from_yaml(w_yaml)

    assert found.timeout == exp_timeout
    assert [hook.name for hook in found.hooks] == exp_names
    assert found.as_yaml == {
        "timeout": exp_timeout,
        "hooks": [hook.as_yaml for hook in found.hooks],
    }
    round_tripped = config_upload_hooks.UploadHooksConfig.from_yaml(
        found.as_yaml,
    )
    assert round_tripped == found


def test_uploadhooksconfig_hooks_for():
    pre_both = _hook("pre_both")
    pre_room = _hook("pre_room", applies_to=("room",))
    post_thread = _hook(
        "post_thread",
        stage="post_store",
        applies_to=("thread",),
    )
    pre_thread = _hook("pre_thread", applies_to=("thread",))
    found = config_upload_hooks.UploadHooksConfig(
        hooks=[pre_both, pre_room, post_thread, pre_thread],
    )

    assert found.hooks_for(PRE_STORE, ROOM) == [pre_both, pre_room]
    assert found.hooks_for(PRE_STORE, THREAD) == [pre_both, pre_thread]
    assert found.hooks_for(POST_STORE, ROOM) == []
    assert found.hooks_for(POST_STORE, THREAD) == [post_thread]
