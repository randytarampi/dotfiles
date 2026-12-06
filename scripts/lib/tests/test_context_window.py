"""Effective local-context contract shared by Pi and OpenCode."""

import pytest

import context_window


@pytest.mark.parametrize(
    ("environ", "default", "expected"),
    [
        ({}, context_window.DEFAULT_CLIENT_CONTEXT_CEILING, 131072),
        ({"DOTFILES_LOCAL_CONTEXT_CEILING": "262144"}, None, 262144),
        ({"DOTFILES_LOCAL_CONTEXT_CEILING": ""}, None, None),
        ({"DOTFILES_LOCAL_CONTEXT_CEILING": "not-a-number"}, 131072, 131072),
        ({"DOTFILES_LOCAL_CONTEXT_CEILING": "0"}, 131072, 131072),
        ({"DOTFILES_LOCAL_CONTEXT_CEILING": "-5"}, 131072, 131072),
        ({"DOTFILES_LOCAL_CONTEXT_CEILING": "8192"}, None, 32768),
    ],
)
def test_configured_client_ceiling(environ, default, expected):
    assert (
        context_window.configured_client_ceiling(default=default, environ=environ)
        == expected
    )


@pytest.mark.parametrize(
    ("native", "ceiling", "expected"),
    [
        (1048576, 131072, 131072),
        (262144, 262144, 262144),
        (None, 131072, 32768),
        (None, 262144, 32768),
        (16384, 131072, 16384),
        ("65536", "131072", 65536),
        (1048576, None, 131072),
    ],
)
def test_resolve_context_window(native, ceiling, expected):
    assert context_window.resolve_context_window(native, ceiling) == expected


@pytest.mark.parametrize(
    ("context", "native_output", "expected"),
    [
        (32768, None, 24576),
        (131072, None, 32768),
        (262144, None, 32768),
        (131072, 8192, 8192),
        (8192, None, 4096),
        (None, None, 24576),
    ],
)
def test_resolve_output_tokens(context, native_output, expected):
    assert context_window.resolve_output_tokens(context, native_output) == expected
