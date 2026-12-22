from __future__ import annotations

import asyncio
import builtins
import importlib
import json
import os
import re
import sys
import types
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.frontend import (
    DATA_FRONTEND_METADATA_URL,
    DATA_FRONTEND_MODULE_URL,
    DOORBELL_CALL_CARD_FILENAME,
    DOORBELL_CALL_CARD_METADATA_FILENAME,
    FRONTEND_DIR,
    FRONTEND_URL_PATH,
    _async_ensure_lovelace_resource,
    _frontend_asset_version,
    _register_frontend_module_url,
    _static_path_config,
    async_setup_frontend,
)

CARD_SOURCE = FRONTEND_DIR / DOORBELL_CALL_CARD_FILENAME
CARD_METADATA_SOURCE = FRONTEND_DIR / DOORBELL_CALL_CARD_METADATA_FILENAME
CARD_ACTIONS_SOURCE = FRONTEND_DIR / "c300x-card-actions.js"
CARD_EDITOR_SOURCE = FRONTEND_DIR / "c300x-card-editor.js"
CARD_LIFECYCLE_SOURCE = FRONTEND_DIR / "c300x-card-lifecycle.js"
CARD_TEMPLATE_SOURCE = FRONTEND_DIR / "c300x-card-template.js"
CARD_RESOLVER_SOURCE = FRONTEND_DIR / "c300x-entity-resolver.js"
CARD_MEDIA_ATTACH_SOURCE = FRONTEND_DIR / "c300x-media-attach.js"
CARD_RINGBACK_SOURCE = FRONTEND_DIR / "c300x-ringback-tone.js"
CARD_RING_PREVIEW_STATE_SOURCE = FRONTEND_DIR / "c300x-ring-preview-state.js"
CARD_STATE_SOURCE = FRONTEND_DIR / "c300x-state-model.js"
CARD_SNAPSHOTS_SOURCE = FRONTEND_DIR / "c300x-stream-snapshots.js"
CARD_TRANSLATIONS_SOURCE = FRONTEND_DIR / "c300x-translations.js"
CARD_WEBRTC_SOURCE = FRONTEND_DIR / "c300x-webrtc-client.js"
CARD_WEBRTC_DEBUG_SOURCE = FRONTEND_DIR / "c300x-webrtc-debug.js"
MANIFEST_SOURCE = Path("custom_components/bticino_c300x/manifest.json")
FRONTEND_MODULE_SOURCES = (
    CARD_SOURCE,
    CARD_METADATA_SOURCE,
    FRONTEND_DIR / "c300x-camera-observations.js",
    FRONTEND_DIR / "c300x-pages.js",
    CARD_ACTIONS_SOURCE,
    CARD_EDITOR_SOURCE,
    CARD_LIFECYCLE_SOURCE,
    FRONTEND_DIR / "c300x-card-media.js",
    CARD_TEMPLATE_SOURCE,
    CARD_RESOLVER_SOURCE,
    FRONTEND_DIR / "c300x-equipment.js",
    FRONTEND_DIR / "c300x-event-history.js",
    FRONTEND_DIR / "c300x-hass-changes.js",
    FRONTEND_DIR / "c300x-intercom.js",
    CARD_MEDIA_ATTACH_SOURCE,
    FRONTEND_DIR / "c300x-media-controls.js",
    FRONTEND_DIR / "c300x-picture-controls.js",
    FRONTEND_DIR / "c300x-media-controls-template.js",
    FRONTEND_DIR / "c300x-media-history.js",
    FRONTEND_DIR / "c300x-media-translations.js",
    FRONTEND_DIR / "c300x-picture-frame.js",
    FRONTEND_DIR / "c300x-quick-replies.js",
    FRONTEND_DIR / "c300x-diagnostics.js",
    CARD_RINGBACK_SOURCE,
    CARD_RING_PREVIEW_STATE_SOURCE,
    FRONTEND_DIR / "c300x-source-view.js",
    FRONTEND_DIR / "c300x-state-events.js",
    CARD_STATE_SOURCE,
    CARD_SNAPSHOTS_SOURCE,
    CARD_TRANSLATIONS_SOURCE,
    FRONTEND_DIR / "c300x-unit-player.js",
    FRONTEND_DIR / "c300x-unit-route.js",
    CARD_WEBRTC_SOURCE,
    CARD_WEBRTC_DEBUG_SOURCE,
)
FRONTEND_IMPORT_VERSION_PATTERN = re.compile(r"\?v=[0-9a-f]{16}")


@dataclass
class _StaticPathConfig:
    url_path: str
    path: str
    cache_headers: bool


class _FakeHttp:
    def __init__(self) -> None:
        self.static_paths: list[_StaticPathConfig] = []

    async def async_register_static_paths(
        self,
        configs: list[_StaticPathConfig],
    ) -> None:
        self.static_paths.extend(configs)


class _FakeHass:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.http = _FakeHttp()
        self.extra_module_urls: list[str] = []

    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        return func(*args)


def test_async_setup_frontend_registers_bundled_card_once(monkeypatch: Any) -> None:
    from homeassistant import components as ha_components

    http_server_module = types.ModuleType("homeassistant.components.http.server")
    http_server_module.StaticPathConfig = _StaticPathConfig
    frontend_module = types.ModuleType("homeassistant.components.frontend")

    def add_extra_js_url(hass: _FakeHass, url: str, es5: bool = False) -> None:
        assert es5 is False
        hass.extra_module_urls.append(url)

    def remove_extra_js_url(hass: _FakeHass, url: str, es5: bool = False) -> None:
        assert es5 is False
        hass.extra_module_urls.remove(url)

    frontend_module.add_extra_js_url = add_extra_js_url
    frontend_module.remove_extra_js_url = remove_extra_js_url
    monkeypatch.setattr(ha_components, "frontend", frontend_module, raising=False)
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.components.http.server",
        http_server_module,
    )
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.components.frontend",
        frontend_module,
    )

    hass = _FakeHass()

    asyncio.run(async_setup_frontend(hass))
    asyncio.run(async_setup_frontend(hass))

    assert hass.http.static_paths == [
        _StaticPathConfig(FRONTEND_URL_PATH, str(FRONTEND_DIR), False)
    ]
    module_url = hass.data[DOMAIN][DATA_FRONTEND_MODULE_URL]
    assert module_url.startswith(
        f"{FRONTEND_URL_PATH}/{DOORBELL_CALL_CARD_FILENAME}?v="
    )
    metadata_url = hass.data[DOMAIN][DATA_FRONTEND_METADATA_URL]
    assert metadata_url.startswith(
        f"{FRONTEND_URL_PATH}/{DOORBELL_CALL_CARD_METADATA_FILENAME}?v="
    )
    assert hass.data[DOMAIN][DATA_FRONTEND_MODULE_URL] == module_url
    assert hass.extra_module_urls == [metadata_url]


def test_static_path_config_uses_legacy_http_export(monkeypatch: Any) -> None:
    import custom_components.bticino_c300x.frontend as frontend_module

    http_module = types.ModuleType("homeassistant.components.http")
    http_module.StaticPathConfig = _StaticPathConfig

    def import_http_module(name: str) -> types.ModuleType:
        if name == "homeassistant.components.http.server":
            raise ModuleNotFoundError(name)
        if name == "homeassistant.components.http":
            return http_module
        raise AssertionError(name)

    monkeypatch.setattr(frontend_module, "import_module", import_http_module)

    assert _static_path_config("/url", "/path", False) == _StaticPathConfig(
        "/url",
        "/path",
        False,
    )


def test_frontend_asset_version_tracks_content_not_mtime(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    import custom_components.bticino_c300x.frontend as frontend_module

    card_path = tmp_path / DOORBELL_CALL_CARD_FILENAME
    card_path.write_text("first", encoding="utf-8")
    os.utime(card_path, (1_700_000_000, 1_700_000_000))
    monkeypatch.setattr(frontend_module, "FRONTEND_DIR", tmp_path)
    first_version = _frontend_asset_version()

    card_path.write_text("second", encoding="utf-8")
    os.utime(card_path, (1_700_000_000, 1_700_000_000))

    assert _frontend_asset_version() != first_version


def test_frontend_asset_version_returns_zero_for_missing_asset(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    import custom_components.bticino_c300x.frontend as frontend_module

    monkeypatch.setattr(frontend_module, "FRONTEND_DIR", tmp_path)

    assert _frontend_asset_version() == "0"


def test_card_resource_url_is_the_url_the_metadata_module_imports(
    monkeypatch: Any,
) -> None:
    """One URL for the card: a second one makes the browser load it twice."""

    import custom_components.bticino_c300x.frontend as frontend_module

    lovelace_const = types.ModuleType("homeassistant.components.lovelace.const")
    lovelace_const.LOVELACE_DATA = "lovelace"
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.components.lovelace.const",
        lovelace_const,
    )
    monkeypatch.setattr(
        frontend_module,
        "_register_frontend_module_url",
        lambda *_args: None,
    )
    base_url = f"{FRONTEND_URL_PATH}/{DOORBELL_CALL_CARD_FILENAME}"
    # An existing install: the resource carries the card file's own hash.
    stale_url = f"{base_url}?v={_frontend_asset_version()}"
    items = [{"id": "installed", "url": stale_url, "type": "module"}]

    class FakeResources:
        def async_items(self) -> list[dict[str, Any]]:
            return items

        async def async_update_item(
            self,
            item_id: str,
            updates: dict[str, Any],
        ) -> None:
            assert item_id == "installed"
            items[0] = {"id": item_id, "url": updates["url"], "type": updates["res_type"]}

    hass = _FakeHass()
    hass.data["lovelace"] = types.SimpleNamespace(resources=FakeResources())

    asyncio.run(async_setup_frontend(hass))

    imported = re.search(
        rf'import "\./({re.escape(DOORBELL_CALL_CARD_FILENAME)}\?v=[0-9a-f]{{16}})";',
        CARD_METADATA_SOURCE.read_text(encoding="utf-8"),
    )
    assert imported is not None
    module_url = hass.data[DOMAIN][DATA_FRONTEND_MODULE_URL]
    assert module_url == f"{FRONTEND_URL_PATH}/{imported[1]}"
    assert module_url != stale_url
    assert items == [{"id": "installed", "url": module_url, "type": "module"}]


def test_card_resource_version_follows_the_bundle_and_survives_a_bare_import(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    import custom_components.bticino_c300x.frontend as frontend_module

    monkeypatch.setattr(frontend_module, "FRONTEND_DIR", tmp_path)
    card = tmp_path / DOORBELL_CALL_CARD_FILENAME
    metadata = tmp_path / DOORBELL_CALL_CARD_METADATA_FILENAME
    card.write_text("card", encoding="utf-8")

    metadata.write_text(
        f'import "./{DOORBELL_CALL_CARD_FILENAME}?v=0123456789abcdef";\n',
        encoding="utf-8",
    )
    assert frontend_module._frontend_card_version() == "0123456789abcdef"

    # Without a readable import the card's own hash still busts the cache.
    metadata.write_text(f'import "./{DOORBELL_CALL_CARD_FILENAME}";\n', encoding="utf-8")
    assert frontend_module._frontend_card_version() == _frontend_asset_version()
    metadata.unlink()
    assert frontend_module._frontend_card_version() == _frontend_asset_version()


def test_frontend_module_registration_handles_missing_frontend(
    monkeypatch: Any,
) -> None:
    real_import = builtins.__import__

    def fake_import(
        name: str,
        globals_: dict[str, Any] | None = None,
        locals_: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        if name == "homeassistant.components" and "frontend" in fromlist:
            raise ImportError
        return real_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    _register_frontend_module_url(_FakeHass(), "/metadata.js", ("/old.js",))


def test_frontend_module_registration_removes_old_urls_and_ignores_add_failure(
    monkeypatch: Any,
) -> None:
    import homeassistant.components as ha_components

    frontend_module = types.ModuleType("homeassistant.components.frontend")
    removed: list[str] = []

    def add_extra_js_url(_hass: _FakeHass, _url: str, es5: bool = False) -> None:
        assert es5 is False
        raise KeyError

    def remove_extra_js_url(_hass: _FakeHass, url: str, es5: bool = False) -> None:
        assert es5 is False
        removed.append(url)

    frontend_module.add_extra_js_url = add_extra_js_url
    frontend_module.remove_extra_js_url = remove_extra_js_url
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.components.frontend",
        frontend_module,
    )
    monkeypatch.setattr(ha_components, "frontend", frontend_module, raising=False)

    _register_frontend_module_url(
        _FakeHass(),
        "/metadata.js",
        ("/old.js", "/metadata.js", None),
    )

    assert removed == ["/old.js"]


def test_lovelace_is_a_hard_dependency_for_card_resource_registration() -> None:
    manifest = json.loads(MANIFEST_SOURCE.read_text(encoding="utf-8"))

    assert "lovelace" in manifest["dependencies"]
    assert "lovelace" not in manifest.get("after_dependencies", [])


def test_frontend_lovelace_resource_is_stable_and_idempotent(
    monkeypatch: Any,
) -> None:
    lovelace_const = types.ModuleType("homeassistant.components.lovelace.const")
    lovelace_const.LOVELACE_DATA = "lovelace"
    collection_module = types.ModuleType("homeassistant.helpers.collection")

    class ItemNotFound(Exception):
        pass

    class FakeResources:
        def __init__(self) -> None:
            self.loaded = False
            self.items = [
                {
                    "id": "old-c300x",
                    "url": f"{FRONTEND_URL_PATH}/{DOORBELL_CALL_CARD_FILENAME}?v=1",
                    "type": "module",
                },
                {
                    "id": "duplicate-c300x",
                    "url": f"{FRONTEND_URL_PATH}/{DOORBELL_CALL_CARD_FILENAME}?v=0",
                    "type": "module",
                },
                {
                    "id": "other",
                    "url": "/hacsfiles/example/example.js",
                    "type": "module",
                },
            ]
            self.created: list[dict[str, Any]] = []
            self.updated: list[tuple[str, dict[str, Any]]] = []
            self.deleted: list[str] = []

        async def async_get_info(self) -> dict[str, int]:
            self.loaded = True
            return {"resources": len(self.items)}

        def async_items(self) -> list[dict[str, Any]]:
            return self.items

        async def async_create_item(self, data: dict[str, Any]) -> dict[str, Any]:
            self.created.append(data)
            item = {"id": "created", "url": data["url"], "type": data["res_type"]}
            self.items.append(item)
            return item

        async def async_update_item(
            self,
            item_id: str,
            updates: dict[str, Any],
        ) -> dict[str, Any]:
            self.updated.append((item_id, updates))
            for item in self.items:
                if item["id"] == item_id:
                    item["url"] = updates["url"]
                    item["type"] = updates["res_type"]
                    return item
            raise ItemNotFound

        async def async_delete_item(self, item_id: str) -> None:
            self.deleted.append(item_id)
            self.items = [item for item in self.items if item["id"] != item_id]

    resources = FakeResources()
    collection_module.ItemNotFound = ItemNotFound
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.components.lovelace.const",
        lovelace_const,
    )
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.helpers.collection",
        collection_module,
    )

    module_url = f"{FRONTEND_URL_PATH}/{DOORBELL_CALL_CARD_FILENAME}?v=2"
    hass = _FakeHass()
    hass.data["lovelace"] = types.SimpleNamespace(resources=resources)

    asyncio.run(_async_ensure_lovelace_resource(hass, module_url))
    asyncio.run(_async_ensure_lovelace_resource(hass, module_url))

    assert resources.loaded is True
    assert resources.created == []
    assert resources.updated == [
        ("old-c300x", {"url": module_url, "res_type": "module"})
    ]
    assert resources.deleted == ["duplicate-c300x"]
    assert resources.items == [
        {
            "id": "old-c300x",
            "url": module_url,
            "type": "module",
        },
        {
            "id": "other",
            "url": "/hacsfiles/example/example.js",
            "type": "module",
        },
    ]


def test_frontend_lovelace_resource_creates_missing_resource(
    monkeypatch: Any,
) -> None:
    lovelace_const = types.ModuleType("homeassistant.components.lovelace.const")
    lovelace_const.LOVELACE_DATA = "lovelace"
    collection_module = types.ModuleType("homeassistant.helpers.collection")

    class ItemNotFound(Exception):
        pass

    class FakeResources:
        def __init__(self) -> None:
            self.items: list[dict[str, Any]] = []
            self.created: list[dict[str, Any]] = []

        def async_items(self) -> list[dict[str, Any]]:
            return self.items

        async def async_create_item(self, data: dict[str, Any]) -> dict[str, Any]:
            self.created.append(data)
            return data

    resources = FakeResources()
    collection_module.ItemNotFound = ItemNotFound
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.components.lovelace.const",
        lovelace_const,
    )
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.helpers.collection",
        collection_module,
    )

    module_url = f"{FRONTEND_URL_PATH}/{DOORBELL_CALL_CARD_FILENAME}?v=2"
    hass = _FakeHass()
    hass.data["lovelace"] = types.SimpleNamespace(resources=resources)

    asyncio.run(_async_ensure_lovelace_resource(hass, module_url))

    assert resources.created == [{"url": module_url, "res_type": "module"}]


def test_frontend_lovelace_resource_handles_missing_manager(
    monkeypatch: Any,
) -> None:
    lovelace_const = types.ModuleType("homeassistant.components.lovelace.const")
    lovelace_const.LOVELACE_DATA = "lovelace"
    collection_module = types.ModuleType("homeassistant.helpers.collection")
    collection_module.ItemNotFound = KeyError
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.components.lovelace.const",
        lovelace_const,
    )
    monkeypatch.setitem(
        sys.modules,
        "homeassistant.helpers.collection",
        collection_module,
    )

    hass = _FakeHass()
    asyncio.run(_async_ensure_lovelace_resource(hass, "/module.js"))
    hass.data["lovelace"] = types.SimpleNamespace(resources=object())
    asyncio.run(_async_ensure_lovelace_resource(hass, "/module.js"))


def test_bundled_card_supports_editor_languages_and_multi_device_config() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    editor_source = CARD_EDITOR_SOURCE.read_text(encoding="utf-8")
    resolver_source = CARD_RESOLVER_SOURCE.read_text(encoding="utf-8")
    translations_source = CARD_TRANSLATIONS_SOURCE.read_text(encoding="utf-8")
    webrtc_source = CARD_WEBRTC_SOURCE.read_text(encoding="utf-8")

    assert 'static getConfigElement()' in source
    assert "function c300xRegisterCustomElements()" not in source
    assert "window.setTimeout(c300xRegisterCustomElements, delay)" not in source
    assert "static getStubConfig(hass, entityId)" in source
    assert "type: C300X_CARD_TYPE" in source
    assert "return {\n      type: C300X_CARD_TYPE," not in source
    assert 'throw new Error("entity is required")' not in source
    assert 'mode: "auto"' in resolver_source
    assert "card_height" not in resolver_source
    assert "card_height" not in translations_source
    assert "hangup_script" not in source
    assert "hangup_script" not in resolver_source
    assert "optional_hangup_script" not in translations_source
    assert "c300xResolveEntity" in source
    assert "c300xRelatedEntity" in source
    assert "C300X_MEDIA_READINESS_KEY" in source
    assert 'getGridOptions()' in source
    assert "_cardHeightRows" not in source
    assert "rows," not in source
    assert "columns: 12" in source
    assert "min_rows: 6" in source
    assert "max_rows: 10" in source
    assert "min_columns: 6" in source
    assert "return this._isHomeCallMode() ? 2 : 7;" in source
    assert 'name: "card_height"' not in source
    assert 'getEntitySuggestion: (hass, entityId)' in source
    assert 'get documentationURL() {\n    return c300xDocumentationUrlOfPage();' in source
    assert 'preview: false' in source
    assert "ll-rebuild" not in source
    assert 'formatEntityName' in source
    assert '<ha-form>' in editor_source
    assert 'selector: { entity_name: {} }' in editor_source
    assert 'context: { entity: "entity" }' in editor_source
    assert 'config_entry_id' in resolver_source
    assert "function c300xAutoRelatedEntityId" not in resolver_source
    assert "function c300xFirstRelatedEntityId" not in resolver_source
    assert "translation_key" in resolver_source
    assert "unique_id" in resolver_source
    assert "C300X_DOORBELL_STATE_TRANSLATION_KEY" not in source
    assert "C300X_HOME_CALL_TRANSLATION_KEY" not in source
    assert ".filter((entityId)" not in source
    assert ".sort((left, right)" not in source
    assert '{ value: "auto", label: this._label("auto_mode") }' in editor_source
    assert "required: c300xNeedsStationChoice(" in editor_source
    assert 'name: "state_entity"' not in editor_source
    assert 'name: "state_label"' not in editor_source
    assert 'name: "doorbell_state_entity"' not in editor_source
    assert 'name: "home_call_entity"' not in editor_source
    assert 'selector: { entity: { domain: "sensor" } }' not in editor_source
    assert 'selector: { entity: { domain: "binary_sensor" } }' not in editor_source
    assert "doorbell_state_entity: entityId" not in source
    assert "home_call_entity: entityId" not in source
    assert "C300XDoorbellCallCardEditor" not in source
    assert 'C300X_CARD_EDITOR_TAG = "c300x-doorbell-call-card-editor"' in editor_source
    assert "customElements.define(C300X_CARD_EDITOR_TAG" in editor_source
    assert 'customElements.get(C300X_CARD_TAG)' in source
    for language in ("en", "de", "fr", "it", "es"):
        assert f"  {language}: {{" in translations_source
    assert '"state_entity"' not in source
    assert "state_label" not in source
    assert "config.doorbell_state_entity" not in resolver_source
    assert "config.home_call_entity" not in resolver_source
    # The card finds its entities by registry role, never by a 2.x entity id.
    for source_text in (source, resolver_source, editor_source):
        assert "bticino_c300x_doorbell_camera" not in source_text
        assert "bticino_c300x_media_readiness" not in source_text
    assert 'C300X_CAMERA_KEY = "doorbell_camera"' in resolver_source
    assert "script.c300x_stop_doorbell_call_simulation" not in source
    assert "<ha-button" not in source
    assert "Answer / Talkback" not in source
    assert "Offer Audio" not in source
    assert "this._closing || !this._pc" in webrtc_source
    assert "unsub();" in webrtc_source


def test_bundled_card_has_central_auto_mode_and_readiness_link() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    actions_source = CARD_ACTIONS_SOURCE.read_text(encoding="utf-8")
    editor_source = CARD_EDITOR_SOURCE.read_text(encoding="utf-8")
    metadata_source = CARD_METADATA_SOURCE.read_text(encoding="utf-8")
    resolver_source = CARD_RESOLVER_SOURCE.read_text(encoding="utf-8")
    template_source = CARD_TEMPLATE_SOURCE.read_text(encoding="utf-8")
    translations_source = CARD_TRANSLATIONS_SOURCE.read_text(encoding="utf-8")

    assert 'mode: "auto"' in resolver_source
    assert 'mode: "auto"' in metadata_source
    assert "hangup_script" not in metadata_source
    assert 'label: c300xLocalize(hass, "doorstation_card")' in source
    assert 'label: c300xMetadataLocalize(hass, "doorstation_card")' in metadata_source
    assert 'mode: "home_call"' not in metadata_source
    assert 'mode: "doorbell_call"' not in metadata_source
    assert 'class="home-action hidden"' in template_source
    assert "handleHomeCallAction" in actions_source
    assert "activeHomeCallSession" in source
    assert "doorstationBlockedByHomeCall" not in source
    assert 'class="readiness hidden"' in template_source
    # The status text gives way itself and the readiness text before it, so
    # the readiness icon never leaves the text column of a narrow card.
    status_rule = template_source.split(".secondary {", 1)[1].split("}", 1)[0]
    assert "flex: 0 1 auto;" in status_rule and "min-width: 0;" in status_rule
    readiness_rule = template_source.split(".readiness {", 1)[1].split("}", 1)[0]
    assert "flex: 0 100 auto;" in readiness_rule and "min-width: 16px;" in readiness_rule
    assert '"/config/repairs"' in source
    assert 'this._config?.show_media_readiness !== false' in source
    assert 'show_media_readiness: this._config.show_media_readiness !== false' in editor_source
    assert "c300xMediaReadinessLabelKey" in source
    assert "media_forwarding_required" in CARD_STATE_SOURCE.read_text(encoding="utf-8")
    assert "media_ready" in translations_source
    assert 'show_media_readiness: "Show media readiness line"' in translations_source
    assert "media_forwarding_required" in translations_source
    assert "open_repairs" in translations_source


def test_picker_metadata_is_split_from_card_custom_element_module() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    metadata_source = CARD_METADATA_SOURCE.read_text(encoding="utf-8")

    assert "c300xCustomCards.push({" in metadata_source
    assert "preview: false" in metadata_source
    assert "doorbell_state_entity: entityId" not in metadata_source
    assert "home_call_entity: entityId" not in metadata_source
    assert "c300xMetadataRegistryEntity" not in metadata_source
    assert "c300xMetadataRelatedCamera" not in metadata_source
    assert "translation_key" in metadata_source
    # The registry role alone marks the camera: no unique id or entity id guess.
    assert "unique_id" not in metadata_source
    assert "bticino_c300x_doorbell_camera" not in metadata_source
    assert "getEntitySuggestion: c300xMetadataEntitySuggestion" in metadata_source
    assert "customElements.define" not in metadata_source
    assert "extends HTMLElement" not in metadata_source
    assert "c300xCustomCards.push({" in source
    assert "preview: false" in source
    assert 'customElements.define(C300X_CARD_TAG, C300XDoorbellCallCard)' in source


def test_bundled_card_handles_missing_microphone_without_breaking_stream() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    webrtc_source = CARD_WEBRTC_SOURCE.read_text(encoding="utf-8")

    assert "async _prepareMicrophone(isCurrent)" in source
    assert 'this._label("microphone_required")' in source
    assert 'this._label("microphone_stream_only")' in source
    assert "this._notice" in source
    # One timeout for the card's notices and the intercom card's refusals.
    state_model = (FRONTEND_DIR / "c300x-state-model.js").read_text(encoding="utf-8")
    assert "export const C300X_NOTICE_TIMEOUT_MS = 2000;" in state_model
    assert "C300X_NOTICE_TIMEOUT_MS,\n" in source and "}, C300X_NOTICE_TIMEOUT_MS);" in source
    assert 'this._showTemporaryNotice(this._label("microphone_required"));' in source
    assert 'this._showTemporaryNotice(this._label("microphone_stream_only"));' in source
    assert "window.setTimeout(() =>" in source
    assert "this._clearNotice();" in source
    assert 'throw new Error(this._label("microphone_required"))' not in source
    assert 'pc.addTransceiver("video", { direction: "recvonly" });' in webrtc_source
    assert 'pc.addTransceiver("audio", { direction: "recvonly" });' in webrtc_source
    assert "navigator.mediaDevices.getUserMedia" not in source
    assert 'typeof getUserMedia !== "function"' in source


def test_bundled_card_marks_external_doorstation_calls_not_controllable() -> None:
    actions_source = CARD_ACTIONS_SOURCE.read_text(encoding="utf-8")
    source = CARD_SOURCE.read_text(encoding="utf-8")
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")
    translations_source = CARD_TRANSLATIONS_SOURCE.read_text(encoding="utf-8")

    assert 'external_call: "External Call"' in translations_source
    assert 'actionDisabled,\n    actionActive: active || action === "answer",' in state_source
    assert 'action === "external_call"' in state_source
    assert 'action === "busy"' in state_source
    assert 'action === "unavailable"' in state_source
    assert 'this._actionButtonEl.disabled = view.actionDisabled || this._renderedRingControl === "";' in source
    assert 'if (view.actionDisabled || action === "external_call") {' in actions_source
    assert 'stateMachineAction === "unavailable"' in state_source
    assert 'mediaState === "idle" || primaryAction === "start_stream"' in state_source
    assert "return false;" in state_source
    assert "attributes.external_media_active === true" in state_source
    assert 'attributes.video_owner === "external_media"' in state_source
    assert 'attributes.external_owner === "external_media"' in state_source


def test_bundled_card_answers_ring_calls_from_camera_state_machine_only() -> None:
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")

    assert "function c300xIsRingCallPending(cameraEntity)" in state_source
    assert "function c300xIsRingCallAvailable(cameraEntity)" in state_source
    assert "c300xMediaState(cameraEntity)" in state_source
    assert "c300xMediaPrimaryAction(cameraEntity)" in state_source
    assert 'action === "answer_ring"' in state_source
    assert state_source.index("const stateMachineAction = c300xStateMachineDoorstationAction") < state_source.index(
        "c300xIsRingCallPending(cameraEntity)"
    )
    assert state_source.index("c300xIsRingCallPending(cameraEntity)") < state_source.index("if (active) {")
    assert 'state === "ringing" || state === "doorbell_pressed"' not in state_source
    assert "&& !c300xIsExternalDoorstationMedia(cameraEntity)" in state_source


def test_bundled_card_starts_ring_preview_without_answer_audio() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")
    webrtc_source = CARD_WEBRTC_SOURCE.read_text(encoding="utf-8")

    assert "async _ensureDoorbellPreview()" in source
    # A unit without a camera has no picture to preview.
    assert "if (view.shouldAutoPreview && !audioOnly) {" in source
    assert 'shouldAutoPreview: action === "answer" && c300xShouldAutoPreviewRing(cameraEntity)' in state_source
    assert "function c300xShouldAutoPreviewRing(cameraEntity)" in state_source
    assert "return c300xIsRingCallPending(cameraEntity);" in state_source
    assert "c300xIsRingPreviewAvailable(cameraEntity)" in state_source
    assert 'c300xMediaState(cameraEntity) === "ring_preview_active"' in state_source
    assert "this._lifecycle.ringPreviewActive = true;" in source
    assert "this._startTalkback({ microphone: false, receiveAudio: false })" in source
    assert "} else if (receiveAudio) {" in webrtc_source


def test_bundled_card_does_not_drop_first_doorstation_click_on_stale_home_call_state() -> None:
    actions_source = CARD_ACTIONS_SOURCE.read_text(encoding="utf-8")
    source = CARD_SOURCE.read_text(encoding="utf-8")
    handler = actions_source[
        actions_source.index("async handlePrimaryAction(") : actions_source.index(
            "if (card._isConfiguredCallActive() || card._lifecycle.startingCall)"
        )
    ]

    assert "card._isConfiguredCallActive()" not in handler
    assert "doorstationBlockedByHomeCall" not in source
    assert "await card._startTalkback();" in handler


def test_bundled_card_mutes_only_local_microphone_tracks() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    template_source = CARD_TEMPLATE_SOURCE.read_text(encoding="utf-8")
    translations_source = CARD_TRANSLATIONS_SOURCE.read_text(encoding="utf-8")

    assert "this._micMuted = false;" in source
    assert 'class="mic-action hidden"' in template_source
    assert 'this._micButtonEl.addEventListener("click"' in source
    assert "this._toggleMicMuted();" in source
    assert "track.enabled = !this._micMuted;" in source
    assert "this._applyMicMuted();" in source
    assert "this._micMuted = false;" in source
    assert 'this._label(this._micMuted ? "unmute_microphone" : "mute_microphone")' in source
    assert 'this._micMuted ? "mdi:microphone-off" : "mdi:microphone"' in source
    assert 'callService("bticino_c300x", "mute' not in source
    assert 'mute_microphone: "Mute microphone"' in translations_source
    assert 'unmute_microphone: "Unmute microphone"' in translations_source


def test_bundled_card_transitions_answer_without_clearing_preview() -> None:
    actions_source = CARD_ACTIONS_SOURCE.read_text(encoding="utf-8")
    source = CARD_SOURCE.read_text(encoding="utf-8")
    template_source = CARD_TEMPLATE_SOURCE.read_text(encoding="utf-8")
    webrtc_source = CARD_WEBRTC_SOURCE.read_text(encoding="utf-8")

    assert "this._transitionWebrtc = null;" in source
    assert '<video class="transition-video" playsinline autoplay></video>' in template_source
    assert "async _startAnsweredDoorbellStream()" in source
    assert "async _replaceDoorbellWebrtcStream({" in source
    assert "this._transitionVideoEl.addEventListener(\"loadeddata\", promote)" in source
    assert "this._transitionVideoEl.addEventListener(\"playing\", promote)" in source
    assert "this._videoEl.srcObject = next.remoteStream;" in source
    assert "previous.close();" in source
    assert "await card._startAnsweredDoorbellStream();" in actions_source
    assert "this._closePeer(true, { keepMediaElement: true });" not in source
    assert "attachOnFirstTrack = false" in webrtc_source
    assert "mediaAttachment.attach();" in webrtc_source


def test_bundled_card_transitions_passive_preview_after_ring_answer() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    lifecycle_source = CARD_LIFECYCLE_SOURCE.read_text(encoding="utf-8")

    update_block = source[
        source.index("  _updateState()") : source.index(
            "  async _ensureDoorbellPreview()",
            source.index("  _updateState()"),
        )
    ]
    passive_start = source.index("async _startPassiveAnsweredDoorbellPreview()")
    passive_block = source[
        passive_start : source.index(
            "  async _replaceDoorbellWebrtcStream",
            passive_start,
        )
    ]
    replace_block = source[
        source.index("async _replaceDoorbellWebrtcStream(") : source.index(
            "  async _prepareMicrophone(isCurrent)",
            source.index("async _replaceDoorbellWebrtcStream("),
        )
    ]

    assert 'mediaState === "ring_active"' in lifecycle_source
    assert "shouldStartPassiveAnsweredPreview" in update_block
    assert "this._startPassiveAnsweredDoorbellPreview();" in update_block
    assert "microphoneStream: null" in passive_block
    assert "receiveAudio: false" in passive_block
    assert "this._lifecycle.doorbellAnswered = false;" in passive_block
    assert "previous.close();" in replace_block
    assert "onPromoted();" in replace_block


def test_bundled_card_does_not_restart_preview_during_answer_transition() -> None:
    actions_source = CARD_ACTIONS_SOURCE.read_text(encoding="utf-8")
    source = CARD_SOURCE.read_text(encoding="utf-8")
    webrtc_source = CARD_WEBRTC_SOURCE.read_text(encoding="utf-8")

    answer_block = actions_source[
        actions_source.index('if (action === "answer") {') : actions_source.index(
            "await card._startTalkback();\n      return;"
        )
    ]
    preview_guard = source[
        source.index("async _ensureDoorbellPreview()") : source.index(
            "this._lifecycle.previewStarting = true;",
            source.index("async _ensureDoorbellPreview()"),
        )
    ]

    assert answer_block.index("await this.answerDoorbellCall();") < answer_block.index(
        "lifecycle.doorbellAnswered = true;"
    )
    assert answer_block.index("lifecycle.doorbellAnswered = true;") < answer_block.index(
        "await card._startAnsweredDoorbellStream();"
    )
    assert "canStartDoorbellPreview" in preview_guard
    assert "transitionActive: !!this._transitionWebrtc" in preview_guard
    assert "const C300X_WEBRTC_DISCONNECTED_GRACE_MS = 10000;" in webrtc_source
    assert "if (this._closing) {\n        return;\n      }\n      const state" in webrtc_source
    assert 'if (state === "closed" || state === "failed") {' in webrtc_source
    assert 'if (state === "disconnected") {' in webrtc_source
    assert "this._scheduleDisconnectedClose();" in webrtc_source
    assert '["closed", "disconnected", "failed"]' not in webrtc_source
    assert "pc.oniceconnectionstatechange = handleConnectionStateChange;" in webrtc_source
    assert "this._clearDisconnectedTimer();" in webrtc_source
    assert (
        'const state = this._pc.connectionState || this._pc.iceConnectionState;\n'
        '      if (state === "disconnected") {\n'
        '        this._handleProviderClosed("disconnected");'
        in webrtc_source
    )
    assert (
        'if (this._closing) {\n                return;\n              }\n'
        '              this._handleProviderClosed(message.reason || "closed");'
        in webrtc_source
    )
    assert (
        '  _handleProviderClosed(reason) {\n'
        in webrtc_source
    )
    assert (
        webrtc_source.index("this._onClosed?.(reason")
        < webrtc_source.index("this.close();", webrtc_source.index("_handleProviderClosed(reason) {"))
    )


def test_bundled_card_suppresses_passive_preview_until_ring_lifecycle_ends() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    lifecycle_source = CARD_LIFECYCLE_SOURCE.read_text(encoding="utf-8")
    ring_preview_source = CARD_RING_PREVIEW_STATE_SOURCE.read_text(encoding="utf-8")

    update_block = source[
        source.index("  _updateState()") : source.index(
            "    const name = this._displayName",
            source.index("  _updateState()"),
        )
    ]
    preview_guard = source[
        source.index("async _ensureDoorbellPreview()") : source.index(
            "this._lifecycle.previewStarting = true;",
            source.index("async _ensureDoorbellPreview()"),
        )
    ]
    closed_handler = source[
        source.index("  _handleWebrtcClosed(reason)") : source.index(
            "  _isHomeCallMode()",
            source.index("  _handleWebrtcClosed(reason)"),
        )
    ]

    assert "this.ringPreviewSuppressed = false;" in lifecycle_source
    assert 'from "./c300x-ring-preview-state.js?v=' in lifecycle_source
    assert "c300xRingLifecycleActive(mediaState)" in lifecycle_source
    assert (
        "c300xShouldResetRingPreviewSuppression(mediaState, previousMediaState)"
        in lifecycle_source
    )
    assert 'mediaState === "ring_pending"' not in update_block
    assert '"ring_pending"' in ring_preview_source
    assert '"ring_preview_active"' in ring_preview_source
    assert '"ring_answering"' in ring_preview_source
    assert '"ring_active"' in ring_preview_source
    assert '"ring_hanging_up"' in ring_preview_source
    assert 'mediaState !== "ring_pending" && mediaState !== "ring_preview_active"' not in source
    assert "const previousMediaState = this.lastMediaState;" in lifecycle_source
    assert "previousRingLifecycleActive" not in source
    assert "this.ringPreviewSuppressed = false;" in lifecycle_source
    assert (
        lifecycle_source.index("this.ringPreviewSuppressed = false;")
        < lifecycle_source.index("if (!ringLifecycleActive)")
    )
    assert "this._closePeer(true);" in update_block
    assert "canStartDoorbellPreview" in preview_guard
    assert "C300X_EXPLICIT_RING_PREVIEW_STOP_REASONS" in lifecycle_source
    assert '"doorbell_video_stopped"' in lifecycle_source
    assert '"doorbell_media_closed"' in lifecycle_source
    assert "const hadPreview = this.ringPreviewActive || this.ringPreviewStarted;" in lifecycle_source
    assert "!this.ringPreviewSuppressed" in lifecycle_source
    assert "this._lifecycle.ringPreviewSuppressed = true;" in closed_handler


def test_bundled_card_uses_media_state_for_answered_ring_call() -> None:
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")

    assert 'action === "hangup"' in state_source
    assert 'mediaState === "ring_answering"' in state_source
    assert 'mediaState === "ring_active"' in state_source
    assert 'mediaState === "ring_hanging_up"' in state_source
    assert state_source.index("const stateMachineAction = c300xStateMachineDoorstationAction") < state_source.index(
        "c300xIsRingCallPending(cameraEntity)"
    )


def test_bundled_card_treats_media_primary_action_as_authoritative() -> None:
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")

    assert "if (!c300xHasMediaPrimaryAction(cameraEntity))" in state_source
    assert 'return "busy";' in state_source
    assert 'return active && !passiveRingPreview ? "hang_up" : "unavailable";' in state_source
    assert state_source.index("const stateMachineAction = c300xStateMachineDoorstationAction") < state_source.index(
        "c300xIsRingCallPending(cameraEntity)"
    )
    assert state_source.index("const stateMachineAction = c300xStateMachineDoorstationAction") < state_source.index(
        "if (c300xIsExternalDoorstationMedia(cameraEntity))"
    )
    assert (
        'doorbellAnswered && (!stateMachineAction || stateMachineAction === "answer")'
        in state_source
    )
    assert 'return passiveRingCall || passiveRingPreview ? "busy" : "hang_up";' in state_source


def test_bundled_card_shows_idle_status_for_idle_stream_action() -> None:
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")

    assert "function c300xDoorstationStatusKey(cameraEntity, action, active)" in state_source
    assert "secondaryKey: c300xDoorstationStatusKey(cameraEntity, action, active)" in state_source
    assert 'action === "stream"' in state_source
    assert 'mediaState === "idle" || cameraEntity?.state === "idle"' in state_source
    assert 'return "idle";' in state_source


def test_bundled_state_model_maps_media_actions_to_buttons() -> None:
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")
    start = state_source.index("export function c300xStateMachineDoorstationAction")
    end = state_source.index("export function c300xHasMediaPrimaryAction")
    function_body = state_source[start:end]

    expected_mappings = {
        'if (action === "answer_ring")': 'return "answer";',
        'if (action === "hangup")': 'return passiveRingCall || passiveRingPreview ? "busy" : "hang_up";',
        'if (action === "stop_stream")': 'return passiveRingPreview ? "busy" : "hang_up";',
        'if (action === "start_stream")': 'return active ? (passiveRingPreview ? "busy" : "hang_up") : "stream";',
        'if (action === "wait")': 'return "busy";',
    }
    for condition, button in expected_mappings.items():
        assert condition in function_body
        assert button in function_body
        assert function_body.index(condition) < function_body.index(button)
    action_start = state_source.index("export function c300xDoorstationAction")
    action_end = state_source.index("export function c300xStateMachineDoorstationAction")
    assert 'return "stream";' in state_source[action_start:action_end]


def test_bundled_card_keeps_on_demand_stoppable_but_blocks_passive_ring_preview() -> None:
    """On-demand media is agent-owned, so any card may stop it -- requiring a
    local stream left sessions nobody could end. A passive ring preview stays
    blocked: there the stop control would hang up someone else's call."""

    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")

    stop_stream_block = state_source[
        state_source.index('if (action === "stop_stream")') : state_source.index(
            'if (action === "start_stream")'
        )
    ]

    assert 'return passiveRingPreview ? "busy" : "hang_up";' in stop_stream_block
    assert "active" not in stop_stream_block.split("return", 1)[1]
    assert 'action === "busy"' in state_source


def test_bundled_card_uses_camera_state_machine_without_state_entity_overrides() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")

    assert "this._hass?.states?.[this._stateEntityId()]" not in source
    assert "c300xStateEntityId" not in source
    assert "c300xCardViewModel({" in source
    assert "c300xIsHomeCallActive(cameraEntity)" in state_source
    assert "c300xIsHomeCallConnected(cameraEntity)" in state_source
    assert "c300xHomeCallStatusKey(cameraEntity)" in state_source
    assert "stateEntity:" not in source
    assert 'mediaState === "home_call_active"' in state_source
    assert 'mediaState === "home_call_ringing"' in state_source
    assert 'return mediaState ? "busy" : cameraEntity.state;' in state_source
    assert "return false;" in state_source


def test_bundled_home_call_card_uses_local_ringback_tone_only_while_ringing() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    resolver_source = CARD_RESOLVER_SOURCE.read_text(encoding="utf-8")
    ringback_source = CARD_RINGBACK_SOURCE.read_text(encoding="utf-8")
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")
    translations_source = CARD_TRANSLATIONS_SOURCE.read_text(encoding="utf-8")

    assert 'from "./c300x-ringback-tone.js?v=' in source
    assert "new C300XRingbackTone" in source
    assert "c300xIsHomeCallRinging(cameraEntity)" in state_source
    assert "this._syncRingbackTone(ownsHomeCall && " in source
    assert "this._stopRingbackTone();" in source
    assert 'mediaState === "home_call_starting"' in state_source
    assert 'mediaState === "home_call_ringing"' in state_source
    assert 'mediaState === "home_call_active"' not in state_source[
        state_source.index("export function c300xIsHomeCallRinging"):
        state_source.index("export function c300xDoorstationAction")
    ]
    assert "createOscillator" in ringback_source
    assert "440" in ringback_source
    assert "480" in ringback_source
    assert "C300X_RINGBACK_ON_MS" in ringback_source
    assert "ringback_tone: true" in resolver_source
    assert "ringback_volume: 12" in resolver_source
    assert 'ringback_tone: "Home Call ringback tone"' in translations_source
    assert 'ringback_volume: "Home Call ringback volume"' in translations_source


def test_frontend_internal_imports_use_bundle_hash_not_release_version() -> None:
    def normalized_bytes(path: Path) -> bytes:
        return FRONTEND_IMPORT_VERSION_PATTERN.sub(
            "?v=__C300X_FRONTEND_BUNDLE__",
            path.read_text(encoding="utf-8"),
        ).encode()

    digest = sha256()
    for source_path in FRONTEND_MODULE_SOURCES:
        digest.update(source_path.name.encode())
        digest.update(b"\0")
        digest.update(normalized_bytes(source_path))
        digest.update(b"\0")
    bundle_version = digest.hexdigest()[:16]

    card_source = CARD_SOURCE.read_text(encoding="utf-8")
    editor_source = CARD_EDITOR_SOURCE.read_text(encoding="utf-8")
    lifecycle_source = CARD_LIFECYCLE_SOURCE.read_text(encoding="utf-8")
    metadata_source = CARD_METADATA_SOURCE.read_text(encoding="utf-8")
    for helper_name in (
        "c300x-translations.js",
        "c300x-entity-resolver.js",
        "c300x-card-editor.js",
        "c300x-card-actions.js",
        "c300x-card-lifecycle.js",
        "c300x-card-template.js",
        "c300x-state-model.js",
        "c300x-stream-snapshots.js",
        "c300x-ringback-tone.js",
        "c300x-webrtc-client.js",
    ):
        assert f'from "./{helper_name}?v={bundle_version}"' in card_source
    for helper_name in (
        "c300x-translations.js",
        "c300x-entity-resolver.js",
    ):
        assert f'from "./{helper_name}?v={bundle_version}"' in editor_source
    assert f'from "./c300x-ring-preview-state.js?v={bundle_version}"' in lifecycle_source
    assert f'import "./{DOORBELL_CALL_CARD_FILENAME}?v={bundle_version}";' in metadata_source
    assert f'import "./c300x-pages.js?v={bundle_version}";' in metadata_source
    assert f'from "./c300x-media-attach.js?v={bundle_version}"' in CARD_WEBRTC_SOURCE.read_text(
        encoding="utf-8"
    )
    assert f'./c300x-webrtc-debug.js?v={bundle_version}' in CARD_WEBRTC_SOURCE.read_text(
        encoding="utf-8"
    )
    assert "1.4.1-dev" not in card_source
    assert "1.4.1-dev" not in metadata_source


def test_hash_check_refuses_relative_import_without_bundle_hash(
    monkeypatch: Any,
    tmp_path: Path,
    capsys: Any,
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    hashes = importlib.import_module("update_frontend_hashes")

    # The shipped card: every relative module path carries the bundle hash.
    assert hashes.unversioned_frontend_imports() == []

    version = "?v=0123456789abcdef"
    (tmp_path / "a.js").write_text(
        f'import {{ b }} from "./b.js{version}";\n'
        'import { c } from "./c.js";\n'
        "import './d.js?v=1.2.3';\n"
        "const LAZY = `./e.js`;\n"
        f'const DEBUG = "./f.js{version}";\n'
        'const page = "https://example.invalid/docs/x.js";\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(hashes, "ROOT", tmp_path)
    monkeypatch.setattr(hashes, "FRONTEND_DIR", tmp_path)
    monkeypatch.setattr(hashes, "FRONTEND_MODULES", ("a.js",))

    failures = hashes.unversioned_frontend_imports()
    assert [failure.split(" in ", 1)[1].split(" (", 1)[0] for failure in failures] == [
        "a.js:2: ./c.js",
        "a.js:3: ./d.js",
        "a.js:4: ./e.js",
    ]

    for arguments in (["--check"], []):
        monkeypatch.setattr(sys, "argv", ["update_frontend_hashes.py", *arguments])
        before = (tmp_path / "a.js").read_text(encoding="utf-8")
        assert hashes.main() == 1
        assert "a.js:2: ./c.js" in capsys.readouterr().err
        assert (tmp_path / "a.js").read_text(encoding="utf-8") == before


def test_doorstation_hangup_stops_backend_before_closing_local_webrtc() -> None:
    actions_source = CARD_ACTIONS_SOURCE.read_text(encoding="utf-8")
    source = CARD_SOURCE.read_text(encoding="utf-8")
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")
    guard_start = actions_source.index("async _withHangupGuard(run)")
    guard_end = actions_source.index("  async hangup()", guard_start)
    guard_body = actions_source[guard_start:guard_end]
    generic_hangup_start = actions_source.index("async hangup()")
    generic_hangup_end = actions_source.index("  async hangupDoorstation()", generic_hangup_start)
    generic_hangup_body = actions_source[generic_hangup_start:generic_hangup_end]
    hangup_start = actions_source.index("async hangupDoorstation()")
    hangup_end = actions_source.index("  hasDoorbellRingCallSession()", hangup_start)
    hangup_body = actions_source[hangup_start:hangup_end]
    ring_session_start = actions_source.index("  hasDoorbellRingCallSession()")
    ring_session_end = actions_source.index("  async stopHomeCall()", ring_session_start)
    ring_session_body = actions_source[ring_session_start:ring_session_end]

    assert "if (card._disposed || lifecycle.hangupInProgress)" in guard_body
    assert "lifecycle.hangupInProgress = true;" in guard_body
    assert "lifecycle.hangupInProgress = false;" in guard_body
    assert "card._closePeer(false);" not in guard_body
    assert guard_body.index("ok = await run(isCurrent);") < guard_body.index("card._closePeer(ok);")
    assert "_hasLocalDoorstationWebrtcSession" not in source
    assert "const homeCallMode = card._lifecycle.activeHomeCallSession || card._isHomeCallMode();" in generic_hangup_body
    assert "this._withHangupGuard(" in generic_hangup_body
    assert "card._closePeer(false);" not in generic_hangup_body
    assert "const hadDoorbellRingCallSession = this.hasDoorbellRingCallSession();" in hangup_body
    assert "this._withHangupGuard(" in hangup_body
    assert "if (hadDoorbellRingCallSession)" in hangup_body
    assert "card._closePeer(false);" not in hangup_body
    assert hangup_body.index(
        "if (hadDoorbellRingCallSession) return this.hangupDoorbellCall({ closePeer: false });"
    ) < hangup_body.index("if (!handoff) await this.stopDoorbellVideo();")
    assert 'hass.callService("bticino_c300x", "hangup_call", this._ringData("hang_up"))' in actions_source
    assert "return card._lifecycle.doorbellAnswered || !!card._answeredRingHere?.();" in ring_session_body
    assert "this._lifecycle.ringPreviewActive" not in ring_session_body
    assert 'mediaState === "ring_active"' in state_source
    assert 'mediaState === "ring_hanging_up"' in state_source


def test_bundled_card_blocks_passive_ring_preview_hangup() -> None:
    actions_source = CARD_ACTIONS_SOURCE.read_text(encoding="utf-8")
    source = CARD_SOURCE.read_text(encoding="utf-8")
    state_source = CARD_STATE_SOURCE.read_text(encoding="utf-8")

    assert "doorbellAnswered," in state_source
    assert "ringPreviewActive," in state_source
    assert (
        "const passiveRingCall = !doorbellAnswered && c300xIsRingCallAvailable(cameraEntity);"
        in state_source
    )
    assert (
        "const passiveRingPreview = active && ringPreviewActive && !doorbellAnswered;"
        in state_source
    )
    assert 'return doorbellAnswered ? "hang_up" : "busy";' in state_source
    assert 'return !doorbellAnswered && ringPreviewActive ? "busy" : "hang_up";' in state_source
    assert "return card._lifecycle.doorbellAnswered || !!card._answeredRingHere?.();" in actions_source
    assert "return this._lifecycle.doorbellAnswered;" not in source


def test_bundled_card_consumes_notification_answer_marker_per_ring_lifecycle() -> None:
    source = CARD_SOURCE.read_text(encoding="utf-8")
    update_block = source[
        source.index("  _updateState()") : source.index(
            "  async _ensureDoorbellPreview()",
            source.index("  _updateState()"),
        )
    ]
    start_block = source[
        source.index("  async _startNotificationAnsweredDoorbellStream()") : source.index(
            "  async _startPassiveAnsweredDoorbellPreview()",
            source.index("  async _startNotificationAnsweredDoorbellStream()"),
        )
    ]
    should_start_block = source[
        source.index("  _shouldStartNotificationAnsweredDoorbellStream(") : source.index(
            "  _ringAnswerLaunchRequest(",
            source.index("  _shouldStartNotificationAnsweredDoorbellStream("),
        )
    ]
    sync_block = source[
        source.index("  _syncRingAnswerLaunchRequest(") : source.index(
            "  _claimRingAnswerLaunchRequest(",
            source.index("  _syncRingAnswerLaunchRequest("),
        )
    ]
    request_block = source[
        source.index("  _ringAnswerLaunchRequest(") : source.index(
            "  _syncRingAnswerLaunchRequest(",
            source.index("  _ringAnswerLaunchRequest("),
        )
    ]
    before_first_stream_await = start_block[: start_block.index("await")]

    assert "C300X_RING_ANSWER_LAUNCH_CLAIMS_KEY" in source
    assert 'this._ringAnswerLaunchClaimKey = "";' in source
    assert "this._syncRingAnswerLaunchRequest(entity, mediaUpdate.ringLifecycleActive);" in update_block
    assert "&& !this._isHomeCallMode()" in should_start_block
    assert "&& this._ringAnswerLaunchPending" in should_start_block
    assert "doorbellAnswered = true" not in before_first_stream_await
    assert "if (started)" in start_block
    assert "this._completeRingAnswerLaunchRequest();" in start_block
    assert "this._failRingAnswerLaunchRequest();" in start_block
    assert "target !== (entity?.entity_id" in request_block
    assert '"1"' not in request_block
    assert "ring?.call_id !== callId" in request_block
    assert "String(ring.press_seq) !== press" in request_block
    assert "if (this._isHomeCallMode())" in sync_block
    assert "this._claimRingAnswerLaunchRequest(entity);" in sync_block
    assert "this._ringAnswerLaunchRequest(entity)?.claimKey !== this._ringAnswerLaunchClaimKey" in sync_block
    assert "this._completeRingAnswerLaunchRequest();" in sync_block
