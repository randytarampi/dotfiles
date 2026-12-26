from iterm_profiles import merge_window_settings


def test_merge_preserves_window_and_unmanaged_keys_only():
    rendered = {
        "Profiles": [
            {
                "Guid": "dotfiles-default-profile-v1",
                "Name": "local",
                "Command": "tmux -CC new -A -s main",
                "Window Type": 0,
                "Ansi 0 Color": {"Red Component": 0.0},
            }
        ]
    }
    existing = {
        "Profiles": [
            {
                "Guid": "dotfiles-default-profile-v1",
                "Window Type": 2,
                "Columns": 120,
                "Disable Window Resizing": True,
                "Use Separate Colors for Light and Dark Mode": True,
            }
        ]
    }
    bookmarks = [
        {
            "Guid": "dotfiles-default-profile-v1",
            "Name": "owner-renamed",
            "Rows": 48,
            "Transparency": 0.5,
            "Ansi 0 Color": {"Red Component": 1.0},
        }
    ]

    profile = merge_window_settings(rendered, existing, bookmarks)["Profiles"][0]

    # Window-tab fields and keys absent from the template are owner-owned.
    assert profile["Window Type"] == 2
    assert profile["Columns"] == 120
    assert profile["Rows"] == 48
    assert abs(profile["Transparency"] - 0.5) < 1e-9
    assert profile["Disable Window Resizing"] is True
    assert profile["Use Separate Colors for Light and Dark Mode"] is True
    # Managed identity, command and appearance stay on the template.
    assert profile["Name"] == "local"
    assert profile["Command"] == "tmux -CC new -A -s main"
    assert profile["Ansi 0 Color"] == {"Red Component": 0.0}


def test_merge_leaves_unmatched_profiles_untouched():
    rendered = {"Profiles": [{"Guid": "new", "Name": "local"}]}
    merged = merge_window_settings(
        rendered,
        {"Profiles": [{"Guid": "other", "Window Type": 2}]},
        [{"Guid": "other", "Columns": 120}],
    )
    assert merged == rendered
