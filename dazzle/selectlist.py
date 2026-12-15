# dazzle/selectlist.py
# Generic selectable-content model for popups that list content types
# (visualizations, post-filters, clock fonts) and let the user enable /
# disable entries. Disabled entries are excluded from rotation (n/b) and
# auto-random; loading by direct index still works (global favorites
# override the disable set by design).
#
# Persistence: a per-type disabled-id set lives in settings.json, e.g.
#   "disabled_scenes": ["comets.json", "tunnel.json"]
# Ids are the vis FILE NAME (basename) — stable across rescan, renames
# of scene ids, and app restarts. An id that no longer exists is simply
# inert.

from .windowing import save_settings
from .permon import focus_ordinal, get_for_monitor, set_for_monitor


class ToggleRejected(Exception):
    """Raised by toggle() when the user tries to disable the last
    enabled item of a list."""


class SelectList:
    """Ordered items + cursor + per-item enabled state."""

    def __init__(self, app, setting_key, items=None, locked_ids=()):
        self.app = app
        self.setting_key = setting_key    # e.g. "disabled_scenes"
        # ids that can never be disabled (e.g. the NONE filter);
        # silently dropped from the disabled set if persisted there
        self.locked_ids = set(locked_ids)
        # items: list of dicts {"id": ..., "name": ...} in display order
        self.items = list(items or [])
        self.cursor = 0
        # lazy init from settings; unknown ids stay (inert).
        # PER-MONITOR (schema v2): reads resolve through permon (a
        # display child with its own divergence wins; else the flat
        # key inherits), writes land in the focused monitor's slot.
        self._ord = lambda: focus_ordinal(app)
        self.disabled = set(get_for_monitor(
            app, self._ord(), setting_key) or [])
        if self.locked_ids:
            self.disabled -= self.locked_ids

    # ---------- state ----------
    def enabled(self, index):
        if not (0 <= index < len(self.items)):
            return True
        return self.items[index]["id"] not in self.disabled

    def enabled_indices(self):
        return [i for i in range(len(self.items)) if self.enabled(i)]

    def count_enabled(self):
        return len(self.enabled_indices())

    def toggle(self, index):
        """Flip enabled state at index. Raises ToggleRejected if this
        would disable the LAST enabled item (caller shows flash+toast).
        Persists on success. Returns the new enabled state."""
        if not (0 <= index < len(self.items)):
            return None
        iid = self.items[index]["id"]
        if iid in self.locked_ids:
            if iid in self.disabled:
                # stale persisted entry: clean it up and treat as on
                self.disabled.discard(iid)
                self._persist()
            return True
        if iid in self.disabled:
            self.disabled.discard(iid)
        else:
            if self.count_enabled() <= 1:
                raise ToggleRejected(iid)
            self.disabled.add(iid)
        self._persist()
        return self.enabled(index)

    # ---------- item source sync ----------
    def sync(self, pairs):
        """Rebuild items from the source registry as (id, name) pairs
        in display order — for scenes, (basename-with-extension,
        basename). Called when the popup opens so rescans and hot
        reloads are reflected. Index i of the source list maps to item
        i, so consumers can translate freely. Cursor follows the same
        index while the count is unchanged, else clamps."""
        old = len(self.items)
        self.items = [{"id": iid, "name": nm} for iid, nm in pairs]
        if len(self.items) != old:
            self.cursor = max(0, min(self.cursor, max(len(self.items) - 1, 0)))

    def cursor_is_last_enabled(self):
        return self.enabled(self.cursor) and self.count_enabled() == 1

    # ---------- navigation helpers for rotation consumers ----------
    def next_enabled(self, index, step=+1):
        """Nearest enabled index stepping from index (exclusive),
        wrapping. None when no enabled item exists."""
        n = len(self.items)
        for k in range(1, n + 1):
            j = (index + step * k) % n
            if self.enabled(j):
                return j
        return None

    def index_of_id(self, iid):
        for i, it in enumerate(self.items):
            if it["id"] == iid:
                return i
        return None

    def _persist(self):
        # PER-MONITOR (schema v2): write into the focused monitor's
        # slot — ordinal 1/master stays flat (as it always was); a
        # display child materializes its per_monitor entry on first
        # write and diverges from there.
        set_for_monitor(self.app, self._ord(), self.setting_key,
                        sorted(self.disabled))
        save_settings(self.app.settings)
