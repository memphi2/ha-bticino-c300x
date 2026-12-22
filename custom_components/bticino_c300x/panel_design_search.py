"""Page-scoped entity choices for the wall keyboard and browser."""

from heapq import nsmallest

from homeassistant.helpers import entity_registry as er

from . import panel_boards, panel_conditions, panel_entry
from .panel_design_view import EditorView
from .panel_details import masked
from .panel_drawing import number
from .smart_home import _text


def suitable(kind, state):
    if kind == "map":
        return state.domain in panel_boards.MAP_DOMAINS and (
            state.domain != "sensor" or panel_boards.point(state) is not None
        )
    if kind in ("gauge", "energy", "distribution", "statistics-graph", "statistic"):
        return state.domain in ("sensor", "number", "input_number", "counter") and (
            state.state in ("unknown", "unavailable") or number(state.state) is not None
        )
    return True


def offered(hass, state):
    """Whether the wall search offers this entity and lets it be added.

    Password texts, hidden entities and configuration or diagnostic entities
    are left out; a restart button stays.
    """
    if masked(state):
        return False
    item = er.async_get(hass).async_get(state.entity_id)
    if item is None:
        return True
    restart = item.domain == "button" and "restart" in (
        item.device_class,
        item.original_device_class,
    )
    return not item.hidden_by and (restart or not item.entity_category)


class EntityPicker(EditorView):
    def picker(self, title, seed, submit, eligible, choose):
        self.pickers[len(self.rows)] = (eligible, choose)
        self.row(title, seed, submit, True)

    def matches(self, query, eligible):
        words = query.casefold().replace("_", " ").split()
        for state in self.hass.states.async_all():
            if not eligible(state) or not offered(self.hass, state):
                continue
            key, name = state.entity_id, state.name
            label = name.casefold()
            target = (label + " " + key).replace("_", " ")
            if all(word in target for word in words):
                yield (bool(words and not label.startswith(words[0])), label, key, name)

    def suggestions(self, index, request, value):
        eligible, choose = self.visible_pickers[index]
        query = value.decode().strip()
        if (
            not request.isdigit()
            or len(request) > 9
            or len(query) > 96
            or not panel_entry.printable(query)
        ):
            raise ValueError
        seq = int(request)
        matches = nsmallest(3, self.matches(query, eligible))
        self.picks = {
            (index, seq, j): (key, eligible, choose)
            for j, (_, _, key, _) in enumerate(matches)
        }
        labels = "".join(
            f"\t{_text(name)}\t{_text(key)}" for _, _, key, name in matches
        )
        return f"DESIGN HINT {seq}{labels}\n".encode()

    def selection(self, index, request):
        seq, _, pos = request.partition(b".")
        if not seq.isdigit() or not pos.isdigit():
            raise ValueError
        match = self.picks.get((index, int(seq), int(pos)))
        if not match:
            raise ValueError
        key, eligible, choose = match

        def use():
            state = self.hass.states.get(key)
            if state is None or not offered(self.hass, state) or not eligible(state):
                raise ValueError
            choose(key)

        return use

    def eligible_entity(self, domain=None):
        domains = (domain,) if domain else self.domains
        excluded = set(self.ids)
        kind = (self.room or {}).get("card")
        # A page card offers only entities it can draw.
        return lambda s: (
            s.domain in domains
            and suitable(kind, s)
            and s.entity_id not in excluded
            and not s.entity_id.endswith(".all")
        )

    def detach(self, key):
        self.ids.remove(key)
        if not self.room and not self.ids:
            self.draft["pages"].pop(self.page)
        if self.room:
            settings = self.room.get("settings", {})
            settings.get("positions", {}).pop(key, None)
            settings.get("children", {}).pop(key, None)
            if key in settings.get("area_controls", ()):
                settings["area_controls"].remove(key)
            if settings.get("entity") == key:
                settings.pop("entity")
            for rule in settings.get("rules", ()):
                if rule.get("entity") == key:
                    rule.pop("entity")

    def replace_entity(self, key):
        state = self.hass.states.get(key)
        if (
            state is None
            or not offered(self.hass, state)
            or not self.eligible_entity()(state)
        ):
            raise ValueError
        old = self.key
        index = self.ids.index(old)
        settings = (self.room or {}).get("settings", {})
        children = settings.get("children", {})
        if old in children:
            children[key] = children[old]
        positions = settings.get("positions", {})
        if old in positions:
            positions[key] = positions[old]
        if settings.get("entity") == old:
            settings["entity"] = key
        for field in ("above", "below"):
            if settings.get(field) == old:
                settings[field] = key
        for rule in settings.get("rules", ()):
            if rule.get("entity") == old:
                rule["entity"] = key
            if (
                rule["operator"] in panel_conditions.COMPARISONS
                and rule.get("value") == old
            ):
                rule["value"] = key
        self.ids.insert(index, key)
        self.detach(old)
        self.restore_unassigned()
        self.finish_section()
        self.open_tile(key)

    def search(self, query, domain=None, *, replace=False):
        self.choose_match = self.replace_entity if replace else self.add
        self.query = query
        self.domain = domain
        self.go(self.results)

    def refine(self, query):
        self.query = query
        self.offset = 0

    def results(self):
        self.title = self.name(self.page) + self.t(
            " · Choose entity", " · Entität wählen"
        )
        eligible = self.eligible_entity(self.domain)
        self.picker(
            self.t("Search", "Suchen"),
            self.query,
            self.refine,
            eligible,
            self.choose_match,
        )
        self.browse(self.query, eligible, self.choose_match)

    def browse(self, query, eligible, choose, *, initial=None):
        # Keep a stable order for the lifetime of this search, even across renames.
        matches = sorted(self.matches(query, eligible)) if initial is None else initial
        self.hits = [(key, name) for _, _, key, name in matches]
        self.hit_filter = eligible
        self.hit_action = choose
        if not self.hits:
            self.title = self.t("No matches", "Keine Treffer")

    def hit_block(self, start):
        if start % 16 or not 0 <= start < len(self.hits):
            raise ValueError
        self.offered.add(start)
        return "".join(
            f"DESIGN HIT {self.generation} {i}\t{_text(name)}\t{_text(key)}\n"
            for i, (key, name) in enumerate(self.hits[start : start + 16], start)
        )

    def hit_callback(self, index):
        if index // 16 * 16 not in self.offered or index >= len(self.hits):
            raise ValueError
        key = self.hits[index][0]

        def choose():
            state = self.hass.states.get(key)
            if (
                state is None
                or not offered(self.hass, state)
                or not self.hit_filter(state)
            ):
                raise ValueError
            self.hit_action(key)

        return choose
