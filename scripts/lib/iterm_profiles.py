"""Merge iTerm2 dynamic-profile window settings from the live profile.

The repository owns the rendered dynamic profile, but iTerm2 lets the owner
edit a profile's Window tab in the UI. Replacing the file with the template
would reset those edits. This helper keeps the template as the managed base
and copies the owner's Window-tab fields (and any key the template does not
manage) from the existing dynamic file and the live ``New Bookmarks`` prefs.
Appearance, font and command keys remain template-managed.
"""

import copy

# iTerm2's Window tab. Keep this explicit: a blanket "existing wins" merge
# would silently stop template updates for colors, fonts and the command.
WINDOW_KEYS = frozenset(
    {
        "Blur",
        "Blur Radius",
        "Columns",
        "Custom Window Title",
        "Disable Window Resizing",
        "Hide After Opening",
        "Lock Window Size",
        "New Tab Title",
        "Only The Default BG Color Uses Transparency",
        "Open New Window",
        "Open Toolbelt",
        "Rows",
        "Screen",
        "Show Rich Tab Content",
        "Space",
        "Transparency",
        "Use Custom Window Title",
        "Use Transparency",
        "Window Title",
        "Window Type",
    }
)


def _profiles(value):
    if isinstance(value, dict):
        profiles = value.get("Profiles")
    elif isinstance(value, list):
        profiles = value
    else:
        profiles = None
    return [profile for profile in profiles or [] if isinstance(profile, dict)]


def _sources_by_guid(collections, targets):
    sources = {}
    for collection in collections:
        for profile in _profiles(collection):
            guid = profile.get("Guid")
            if isinstance(guid, str) and guid in targets:
                sources.setdefault(guid, []).append(profile)
    return sources


def _apply_source(profile, source):
    for key, value in source.items():
        if key not in profile or key in WINDOW_KEYS:
            profile[key] = copy.deepcopy(value)


def merge_window_settings(rendered, existing_target=None, bookmarks=None):
    """Return ``rendered`` with owner Window-tab edits preserved.

    ``rendered`` is the template dict. ``existing_target`` is the prior
    DynamicProfiles JSON (possibly minimal after an iTerm UI save) and
    ``bookmarks`` is iTerm2's live ``New Bookmarks`` list. A profile is matched
    by ``Guid``. Source values override the template only for Window keys or
    for keys the template does not contain at all.
    """
    merged = copy.deepcopy(rendered)
    targets = {
        profile.get("Guid"): profile
        for profile in _profiles(merged)
        if isinstance(profile.get("Guid"), str)
    }
    sources = _sources_by_guid(
        (existing_target, {"Profiles": bookmarks or []}), targets
    )
    for guid, profile in targets.items():
        for source in sources.get(guid, []):
            _apply_source(profile, source)
    return merged
