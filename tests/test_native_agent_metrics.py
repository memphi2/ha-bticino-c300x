from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _c300x_run_loop_body(text: str) -> str:
    run_body = text.rsplit("int c300x_run", maxsplit=1)[1]
    return run_body.split("while (!shutdown_requested) {", maxsplit=1)[1].split(
        "int poll_result = poll(",
        maxsplit=1,
    )[0]


def test_native_agent_metrics_reads_memory_only_inside_metrics_sample() -> None:
    text = (ROOT / "native_agent" / "src" / "system_metrics.c").read_text(
        encoding="utf-8"
    )
    sample_body = text.rsplit(
        "int c300x_system_metrics_read_sample",
        maxsplit=1,
    )[1].split("int c300x_system_metrics_json", maxsplit=1)[0]

    assert "read_memory_metrics(" in sample_body
    assert text.count("read_memory_metrics(") == 2
    watchdog = (
        ROOT / "native_agent" / "src" / "system_metrics_watchdog.c"
    ).read_text(encoding="utf-8")
    assert "static int metric_changed_points(" in watchdog


def test_native_agent_metrics_does_not_mark_unsent_samples_as_dispatched() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    immediate = text.rsplit("static void system_metrics_dispatch_now", maxsplit=1)[1].split(
        "static void system_metrics_dispatch_if_due", maxsplit=1
    )[0]
    assert 'dispatch_event(config, runtime, "system.metrics_changed", data, 30);' in immediate
    assert "c300x_system_metrics_monitor_delivered" not in immediate
    assert "runtime->metrics.delivery_pending = 1;" in immediate


def test_native_agent_metrics_monitor_wakes_without_subscribers_for_safety() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    poll_body = _c300x_run_loop_body(text)

    assert "if (system_metrics_monitor_active(config))" in poll_body


def test_native_agent_metrics_dispatch_loop_runs_internal_monitor() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")

    assert (
        "if (system_metrics_monitor_active(config)) {\n"
        "            system_metrics_dispatch_if_due(config, runtime, time(NULL));\n"
        "        }"
        in text
    )


def test_native_agent_metrics_push_high_cpu_samples_for_watchdog() -> None:
    text = (ROOT / "native_agent" / "src" / "system_metrics_monitor.c").read_text(encoding="utf-8")
    assert "|| (sample.has_cpu_usage && sample.cpu_usage_percent >= 90.0)" in text
    assert text.index("c300x_system_metrics_cpu_watchdog_apply(") < text.index("return !monitor->delivered_initialized")
    assert "subscription" not in text


def test_native_agent_metrics_cpu_watchdog_stops_owned_media_only() -> None:
    text = (
        ROOT / "native_agent" / "src" / "system_metrics_watchdog.c"
    ).read_text(encoding="utf-8")

    assert "#define C300X_SYSTEM_METRICS_CPU_WATCHDOG_PERCENT 90.0" in text
    assert "#define C300X_SYSTEM_METRICS_CPU_WATCHDOG_SECONDS 300" in text
    assert "*high_cpu_since = now;" in text
    assert "*tripped_at = now;" in text
    assert "c300x_video_doorbell_call_hangup(video);" in text
    assert "c300x_video_home_call_stop(video);" in text
    assert "c300x_video_stop(video);" in text
    assert "!status.external_media_active" in text


def test_native_agent_metrics_snapshot_registration_is_subscriber_gated() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    post_body = text.split("static void handle_subscriptions_post", maxsplit=1)[1].split(
        "static void handle_display_bridge_status",
        maxsplit=1,
    )[0]
    dispatch_now_body = text.rsplit(
        "static void system_metrics_dispatch_now",
        maxsplit=1,
    )[1].split("static void system_metrics_dispatch_if_due", maxsplit=1)[0]

    assert "c300x_system_metrics_read_sample(" not in post_body
    assert (
        'if (subscription_matches_event(&runtime->subscriptions[0], "system.metrics_changed"))'
        in post_body
    )
    assert dispatch_now_body.index("system_metrics_watch_active") < (
        dispatch_now_body.index("c300x_system_metrics_json")
    )
    assert "c300x_system_metrics_read_sample" not in dispatch_now_body


def test_native_agent_maintenance_requires_token_even_in_no_auth_mode() -> None:
    text = (ROOT / "native_agent" / "src" / "http_auth.c").read_text(encoding="utf-8")
    maintenance_body = text.rsplit(
        "int maintenance_authorized",
        maxsplit=1,
    )[1].split("int maintenance_auth_available", maxsplit=1)[0]

    assert "if (config->api_no_auth)" not in maintenance_body
    assert "config->api_no_auth && config->maintenance_no_auth_allowed" in maintenance_body
    assert "has_valid_maintenance_token(config, request)" in maintenance_body
    token_body = text.split("static int has_valid_maintenance_token", maxsplit=1)[1].split(
        "int maintenance_authorized", maxsplit=1,
    )[0]
    assert "config->maintenance_admin_token[0] == '\\0'" in token_body
    assert "constant_time_equal(" in token_body


def test_native_agent_device_user_status_does_not_expose_sip_identity() -> None:
    body = (ROOT / "native_agent/src/device_user_report.c").read_text(encoding="utf-8")

    assert '"\\"domain_present\\":%s,"' in body
    assert '"\\"device_user_present\\":%s,"' in body
    assert '"\\"media_identity_available\\":%s,"' in body
    assert '"\\"from_aor\\"' not in body
    assert '"\\"to_aor\\"' not in body
    assert '"\\"device_domain\\"' not in body
    assert '"\\"homeassistant_aor\\"' not in body
    assert '"\\"route_int\\"' not in body
    assert '"\\"route_ext\\"' not in body
    assert '"\\"digest\\"' not in body
    assert "device_routing_update_sha256" not in body
    assert "device_routing_update_backup_sha256" not in body


def test_native_agent_device_user_status_reports_read_availability() -> None:
    body = (ROOT / "native_agent/src/device_user_report.c").read_text(encoding="utf-8")
    read_status = (ROOT / "native_agent" / "src" / "device_user.c").read_text(
        encoding="utf-8"
    )

    assert '"\\"ok\\":%s,"' in body
    assert '"\\"status_available\\":%s,"' in body
    assert "status->status_available ? \"true\" : \"false\"" in body
    assert "status->status_available = 1;" in read_status
    assert "status->status_available = 0;" in read_status


def test_native_agent_self_test_names_the_missing_media_identity_half() -> None:
    """media_identity_available is domain AND user. Testing it first made the
    dedicated "user missing" reason unreachable, so a user that was simply
    never created was reported as a missing media identity."""

    text = (ROOT / "native_agent" / "src" / "self_test.c").read_text(encoding="utf-8")
    block = text.split("if (!c300x_device_user_read_status(&user_status))", maxsplit=1)[
        1
    ].split("if (user_status.status_available)", maxsplit=1)[0]

    domain_index = block.index("!user_status.domain_present")
    user_index = block.index("!user_status.homeassistant_user_present")
    identity_index = block.index('user_reason = "media_identity_missing";')
    missing_index = block.index('user_reason = "homeassistant_user_missing";')

    # Both halves are reachable, and the domain decides which one is reported.
    assert domain_index < user_index
    assert domain_index < identity_index < missing_index
    assert "!user_status.media_identity_available" not in block
    assert 'user_reason = "homeassistant_user_ok";' in block


def test_native_agent_self_test_marks_unavailable_device_user_failed() -> None:
    text = (ROOT / "native_agent" / "src" / "self_test.c").read_text(
        encoding="utf-8"
    )

    assert "user_ok = 0;" in text
    assert "device_routing_ok = 0;" in text
    assert 'user_reason = "device_user_status_unavailable";' in text
    assert "check_json(user_ok)" in text
    assert "check_json(device_routing_ok)" in text


def test_native_agent_self_test_keeps_device_routing_independent_from_qml_label() -> None:
    text = (ROOT / "native_agent" / "src" / "self_test.c").read_text(
        encoding="utf-8"
    )
    block = text.split(
        "if (user_status.status_available && user_status.supported\n"
        "            && user_status.homeassistant_user_present)",
        maxsplit=1,
    )[1].split("if (!agent_init_script_present)", maxsplit=1)[0]

    assert "device_routing_ok = routing_read_ok\n                && routing_status.patched;" in block
    assert "media_user_label_patched" not in text
    assert "run_qml_status_script" not in text


def test_native_agent_device_user_default_does_not_opt_in_to_external_route() -> None:
    text = (ROOT / "native_agent" / "src" / "device_user.c").read_text(
        encoding="utf-8"
    )

    assert "ensure_route_target(&route_int" in text
    assert "ensure_route_target(&route_ext" not in text
    assert "remove_route_target(&route_ext" in text
    # A request without smartphone_ring_ha leaves the smartphone route as it is.
    route = (ROOT / "native_agent" / "src" / "http_device_user.c").read_text(encoding="utf-8")
    assert "int smartphone_ring_ha = -1;" in route
    assert "user_is_homeassistant(user)" in text


def test_native_agent_device_user_removes_only_homeassistant_from_external_route(
    tmp_path: Path,
) -> None:
    test_source = tmp_path / "device_user_route_test.c"
    test_binary = tmp_path / "device_user_route_test"
    test_source.write_text(
        textwrap.dedent(
            r'''
            #include <stdio.h>
            #include <stdlib.h>
            #include <string.h>

            #include "src/string_util.c"
            #include "src/sha256.c"
            #include "src/file_atomic.c"
            #include "src/file_atomic_private.c"
            #include "src/file_io.c"
            #include "src/device_detect.c"
            #include "src/smartphone_route.c"
            #include "src/device_user.c"
            int c300x_device_sip_reload(void) { abort(); }

            static int check_route(
                const char *initial,
                const char *expected,
                int expected_changed
            )
            {
                struct file_buffer route;
                int changed = 0;
                char error[128] = {0};

                memset(&route, 0, sizeof(route));
                route.data = strdup(initial);
                if (route.data == NULL) {
                    return 10;
                }
                route.len = strlen(initial);
                route.mode = 0644;
                route.exists = 1;
                if (!remove_route_target(&route, &changed, error, sizeof(error))) {
                    fprintf(stderr, "remove_route_target failed: %s\n", error);
                    free(route.data);
                    return 11;
                }
                if (changed != expected_changed) {
                    fprintf(stderr, "changed=%d expected=%d\n", changed, expected_changed);
                    free(route.data);
                    return 12;
                }
                if (strcmp(route.data, expected) != 0) {
                    fprintf(stderr, "route mismatch\nactual:   %s\nexpected: %s\n", route.data, expected);
                    free(route.data);
                    return 13;
                }
                free(route.data);
                return 0;
            }

            int main(void)
            {
                int rc;

                rc = check_route(
                    "<sip:alluser@example.test> <sip:c300x@example.test>, <sip:homeassistant-a1@example.test>\n"
                    "<sip:family@example.test> <sip:phone@example.test>\n",
                    "<sip:alluser@example.test> <sip:c300x@example.test>\n"
                    "<sip:family@example.test> <sip:phone@example.test>\n",
                    1
                );
                if (rc != 0) {
                    return rc;
                }
                rc = check_route(
                    "<sip:alluser@example.test> <sip:homeassistant@example.test>\n"
                    "<sip:family@example.test> <sip:phone@example.test>\n",
                    "<sip:family@example.test> <sip:phone@example.test>\n",
                    1
                );
                if (rc != 0) {
                    return rc;
                }
                rc = check_route(
                    "<sip:alluser@example.test> <sip:c300x@example.test>\n",
                    "<sip:alluser@example.test> <sip:c300x@example.test>\n",
                    0
                );
                if (rc != 0) {
                    return rc;
                }
                return 0;
            }
            '''
        ),
        encoding="utf-8",
    )

    compile_result = subprocess.run(
        [
            "gcc",
            "-std=c11",
            "-D_DEFAULT_SOURCE",
            "-D_POSIX_C_SOURCE=200809L",
            "-I.",
            str(test_source),
            "-o",
            str(test_binary),
        ],
        cwd=ROOT / "native_agent",
        check=False,
        capture_output=True,
        text=True,
    )
    assert compile_result.returncode == 0, compile_result.stderr

    run_result = subprocess.run(
        [str(test_binary)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert run_result.returncode == 0, run_result.stderr


@pytest.mark.parametrize("device_user", ["c300x", "c100x"])
def test_native_agent_device_user_bootstraps_local_only_flexisip_files(
    tmp_path: Path, device_user: str
) -> None:
    flexisip_dir = tmp_path / "etc" / "flexisip"
    users_dir = flexisip_dir / "users"
    flexisip_config = tmp_path / "home" / "bticino" / "cfg" / "flexisip.conf"
    domain_file = flexisip_dir / "domain-registration.conf"
    users_file = users_dir / "users.db.txt"
    accounts_file = users_dir / "accounts.txt"
    route_int = users_dir / "route_int.conf"
    route_ext = users_dir / "route_ext.conf"
    route_conf = users_dir / "route.conf"
    test_source = tmp_path / "device_user_bootstrap_test.c"
    test_binary = tmp_path / "device_user_bootstrap_test"
    station_xml = tmp_path / "dbfiles_ws.xml"
    c100x_display = tmp_path / "BtClass100"
    qt5_lib = tmp_path / "libQt5Core.so.5"
    firmware = "1.5.8" if device_user == "c100x" else "1.7.19"
    station_xml.write_text(
        f"<root><webserver_type>{device_user.upper()}</webserver_type>"
        f"<ver_webserver>{firmware}</ver_webserver></root>",
        encoding="utf-8",
    )
    if device_user == "c100x":
        c100x_display.touch()
        qt5_lib.touch()

    flexisip_dir.mkdir(parents=True)
    flexisip_config.parent.mkdir(parents=True)
    flexisip_config.write_text(
        "[module::Registrar]\n"
        "reg-domains=local-device.example\n"
        "[module::Authentication]\n"
        "auth-domains=ignored.example\n",
        encoding="utf-8",
    )
    test_source.write_text(
        textwrap.dedent(
            f'''
            #include <stdio.h>
            #include <stdlib.h>
            #include <string.h>
            #include <unistd.h>

            #define FLEXISIP_CONFIG_FILE {json.dumps(str(flexisip_config))}
            #define FLEXISIP_DOMAIN_FILE {json.dumps(str(domain_file))}
            #define FLEXISIP_USERS_DIR {json.dumps(str(users_dir))}
            #define FLEXISIP_USERS_FILE {json.dumps(str(users_file))}
            #define FLEXISIP_ACCOUNTS_FILE {json.dumps(str(accounts_file))}
            #define FLEXISIP_ROUTE_INT_FILE {json.dumps(str(route_int))}
            #define FLEXISIP_ROUTE_EXT_FILE {json.dumps(str(route_ext))}
            #define FLEXISIP_ROUTE_ACTIVE_FILE {json.dumps(str(route_conf))}
            #define C300X_DEVICE_INFO_XML {json.dumps(str(station_xml))}
            #define C300X_C100X_DISPLAY_MARKER {json.dumps(str(c100x_display))}
            #define C300X_QT5_DISPLAY_MARKER {json.dumps(str(qt5_lib))}
            #define DEVICE_USER "{device_user}"

            #include "src/string_util.c"
            #include "src/sha256.c"
            #include "src/file_atomic.c"
            #include "src/file_atomic_private.c"
            #include "src/file_io.c"
            #include "src/device_detect.c"
            #include "src/smartphone_route.c"
            #include "src/device_user.c"
            int c300x_device_sip_reload(void) {{ abort(); }}

            static char *read_all(const char *path)
            {{
                FILE *fp = fopen(path, "rb");
                long len;
                char *data;

                if (fp == NULL) {{
                    return NULL;
                }}
                if (fseek(fp, 0, SEEK_END) != 0) {{
                    fclose(fp);
                    return NULL;
                }}
                len = ftell(fp);
                if (len < 0 || fseek(fp, 0, SEEK_SET) != 0) {{
                    fclose(fp);
                    return NULL;
                }}
                data = calloc((size_t)len + 1, 1);
                if (data == NULL) {{
                    fclose(fp);
                    return NULL;
                }}
                if (fread(data, 1, (size_t)len, fp) != (size_t)len && ferror(fp)) {{
                    free(data);
                    fclose(fp);
                    return NULL;
                }}
                fclose(fp);
                return data;
            }}

            int main(void)
            {{
                struct c300x_device_user_status status;
                struct c300x_device_user_identity identity;
                char error[128] = {{0}};
                char *users;
                char *accounts;
                char *internal_route;
                char *external_route;
                char link_target[512] = {{0}};
                ssize_t link_len;

                if (!c300x_device_user_ensure_mode(&status, "Home Assistant Lab", -1, error, sizeof(error))) {{
                    fprintf(stderr, "ensure failed: %s\\n", error);
                    return 10;
                }}
                if (!status.homeassistant_user_present || !status.media_identity_available) {{
                    fprintf(
                        stderr,
                        "unexpected status after ensure: ha=%d media=%d domain=%d error=%s\\n",
                        status.homeassistant_user_present,
                        status.media_identity_available,
                        status.domain_present,
                        status.error
                    );
                    return 11;
                }}
                if (!status.route_int_homeassistant_present || status.route_ext_homeassistant_present || !status.routes_consistent) {{
                    fprintf(stderr, "unexpected route status after ensure\\n");
                    return 12;
                }}
                users = read_all(FLEXISIP_USERS_FILE);
                accounts = read_all(FLEXISIP_ACCOUNTS_FILE);
                internal_route = read_all(FLEXISIP_ROUTE_INT_FILE);
                external_route = read_all(FLEXISIP_ROUTE_EXT_FILE);
                if (users == NULL || accounts == NULL || internal_route == NULL || external_route == NULL) {{
                    fprintf(stderr, "missing generated flexisip files\\n");
                    return 13;
                }}
                if (
                    strstr(users, "version:1\\n") == NULL
                    || strstr(users, "homeassistant-") == NULL
                    || strstr(users, "@local-device.example md5:") == NULL
                    || strstr(users, DEVICE_USER "@local-device.example") != NULL
                ) {{
                    fprintf(stderr, "unexpected users file: %s\\n", users);
                    return 14;
                }}
                if (strcmp(accounts, "Home Assistant Lab|homeassistant\\n") != 0) {{
                    fprintf(stderr, "unexpected accounts file: %s\\n", accounts);
                    return 15;
                }}
                if (
                    strstr(internal_route, "<sip:alluser@local-device.example> <sip:homeassistant-") == NULL
                    || strstr(internal_route, "@local-device.example>") == NULL
                ) {{
                    fprintf(stderr, "unexpected route_int file: %s\\n", internal_route);
                    return 16;
                }}
                if (strstr(external_route, "homeassistant") != NULL) {{
                    fprintf(stderr, "homeassistant leaked to route_ext: %s\\n", external_route);
                    return 17;
                }}
                link_len = readlink(FLEXISIP_ROUTE_ACTIVE_FILE, link_target, sizeof(link_target) - 1);
                if (link_len <= 0 || strcmp(link_target, FLEXISIP_ROUTE_INT_FILE) != 0) {{
                    fprintf(stderr, "route.conf does not point to route_int\\n");
                    return 18;
                }}
                if (!c300x_device_user_media_identity(NULL, &identity)) {{
                    fprintf(stderr, "media identity unavailable\\n");
                    return 19;
                }}
                if (
                    strcmp(identity.domain, "local-device.example") != 0
                    || strncmp(identity.from_user, "homeassistant-", 14) != 0
                    || strcmp(identity.to_aor, DEVICE_USER "@local-device.example") != 0
                ) {{
                    fprintf(
                        stderr,
                        "unexpected identity: domain=%s from=%s to=%s\\n",
                        identity.domain,
                        identity.from_user,
                        identity.to_aor
                    );
                    return 20;
                }}
                free(users);
                free(accounts);
                free(internal_route);
                free(external_route);
                return 0;
            }}
            '''
        ),
        encoding="utf-8",
    )

    compile_result = subprocess.run(
        [
            "gcc",
            "-std=c11",
            "-D_DEFAULT_SOURCE",
            "-D_POSIX_C_SOURCE=200809L",
            "-I.",
            str(test_source),
            "-o",
            str(test_binary),
        ],
        cwd=ROOT / "native_agent",
        check=False,
        capture_output=True,
        text=True,
    )
    assert compile_result.returncode == 0, compile_result.stderr

    run_result = subprocess.run(
        [str(test_binary)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert run_result.returncode == 0, run_result.stderr


def test_native_agent_openwebnet_address_events_do_not_use_greedy_scanf() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")

    assert "parse_openwebnet_address_event(" in text
    assert "%31[0-9#]##" not in text


def test_native_agent_smartphone_forwarding_events_are_change_based() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    runtime = (ROOT / "native_agent/src/http_runtime.h").read_text(encoding="utf-8")
    smartphone_forwarding = (
        ROOT / "native_agent" / "src" / "smartphone_forwarding.c"
    ).read_text(encoding="utf-8")
    event_body = text.split("static int map_openwebnet_event", maxsplit=1)[1].split(
        "static void handle_udp_event",
        maxsplit=1,
    )[0]
    remember_body = text.split(
        "static void remember_smartphone_forwarding_mode",
        maxsplit=1,
    )[1].split("static void remember_ringer_muted", maxsplit=1)[0]
    state_body = text.split("static void api_state", maxsplit=1)[1].split(
        "static void handle_system_metrics",
        maxsplit=1,
    )[0]

    assert "struct c300x_setting_state forwarding_state;" in runtime
    assert "c300x_smartphone_code_from_reply(msg, &code)" in event_body
    assert "remember_smartphone_forwarding_mode(runtime, code, msg)" in event_body
    assert "c300x_setting_observe(&runtime->forwarding_state" in remember_body
    assert "dispatch_setting_state" in remember_body
    assert "c300x_video_set_ring_forwarding_enabled" not in remember_body
    assert '\\"smartphone_forwarding\\":%s' in state_body
    assert "refresh_smartphone_forwarding_mode(config, runtime)" in text
    assert 'return "unprovisioned";' in smartphone_forwarding
    assert '*#8**#37*3##' not in text
    assert "invalid_smartphone_forwarding_mode" in text
    assert "runtime->forwarding_state.last_valid == 1" in text


def test_native_agent_ringer_events_are_change_based() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    runtime = (ROOT / "native_agent/src/http_runtime.h").read_text(encoding="utf-8")
    text += (ROOT / "native_agent/src/ringer_protocol.h").read_text(encoding="utf-8")
    text += (ROOT / "native_agent/src/ringer_protocol.c").read_text(encoding="utf-8")
    openwebnet_text = (ROOT / "native_agent" / "src" / "openwebnet.c").read_text(encoding="utf-8")
    event_body = text.split("static int map_openwebnet_event", maxsplit=1)[1].split(
        "static void handle_udp_event",
        maxsplit=1,
    )[0]
    note_body = text.split(
        "static void remember_ringer_muted",
        maxsplit=1,
    )[1].split("static void refresh_smartphone_forwarding_mode", maxsplit=1)[0]
    volume_note_body = text.split(
        "static void remember_ringer_volume",
        maxsplit=1,
    )[1].split("static void sync_ring_receiver_for_forwarding", maxsplit=1)[0]
    state_body = text.split("static void api_state", maxsplit=1)[1].split(
        "static void handle_system_metrics",
        maxsplit=1,
    )[0]

    assert "struct c300x_setting_state ringer_muted_state;" in runtime
    assert "struct c300x_setting_state ringer_volume_state;" in runtime
    assert "#define C300X_RINGER_VOLUME_MIN 0" in text
    assert "#define C300X_RINGER_VOLUME_ACTIVE_MIN 0" in text
    assert "#define C300X_RINGER_VOLUME_MAX 10" in text
    assert "#define C300X_RINGER_VOLUME_STEP 1" in text
    assert "#define C300X_RINGER_VOLUME_OPENWEBNET_MAX 100" in text
    assert "#define C300X_RINGER_VOLUME_OPENWEBNET_STEP 10" in text
    assert "int c300x_ringer_volume_from_openwebnet_code(int code)" in text
    assert "int c300x_ringer_volume_to_openwebnet_code(int volume)" in text
    assert "code / C300X_RINGER_VOLUME_OPENWEBNET_STEP" in text
    assert "volume * C300X_RINGER_VOLUME_OPENWEBNET_STEP" in text
    assert "static int ringer_mute_is_ring_answer_transition" in text
    ringer_answer_body = text.split(
        "static int ringer_mute_is_ring_answer_transition",
        maxsplit=1,
    )[1].split("static void remember_ringer_volume", maxsplit=1)[0]
    assert "status.ring_audio_active" in ringer_answer_body
    assert "status.ring_answer_requested" in ringer_answer_body
    assert "status.ring_answered" in ringer_answer_body
    assert "remember_ringer_muted(runtime, muted, msg, NULL)" in event_body
    assert event_body.index("ringer_mute_is_ring_answer_transition(runtime, muted)") < event_body.index(
        "remember_ringer_muted(runtime, muted, msg, NULL)"
    )
    read_body = text.split("static void handle_ringer_get(", maxsplit=1)[1].split(
        "static int handle_ringer_post(", maxsplit=1,
    )[0]
    # A read during an answered ring must not record the call's mute as the setting.
    assert read_body.index("ringer_mute_is_ring_answer_transition(runtime, muted == 1)") < read_body.index(
        "remember_ringer_status(runtime, body, muted, volume)"
    )
    assert "remember_ringer_volume(runtime, volume," in read_body
    # The reply reports the remembered setting instead of the call's mute.
    assert "c300x_ringer_report_setting(body, sizeof(body), !runtime->ringer_muted_state.known ? -1" in read_body
    assert "runtime->ringer_muted_state.last_valid" in read_body
    assert "ringer_volume_from_reply(msg, &code)" in event_body
    assert "remember_ringer_volume(runtime, code, msg)" in event_body
    assert "c300x_setting_observe(&runtime->ringer_muted_state" in note_body
    assert "c300x_setting_observe(&runtime->ringer_volume_state" in volume_note_body
    assert 'remember_ringer_muted(runtime, muted_readback, muted_reply, "gui_command")' in text
    assert "remember_ringer_volume(runtime, volume_readback, volume_readback_reply)" in text
    assert "ringer_volume_not_applied" in text
    assert "ringer_volume_readback_failed" in text
    assert "#define C300X_RINGER_VOLUME_SETTLE_MS 1000" in text
    assert "c300x_openwebnet_write_readback(" in text
    assert "c300x_openwebnet_write_readback(" in openwebnet_text
    assert "drain_openwebnet_frames(fd)" in openwebnet_text
    assert '"*#8**41##"' in text
    assert "volume_readback = volume;" not in text
    assert '\\"ringer_muted\\":%s' in state_body
    assert '\\"ringer_volume\\":%s' in state_body


def test_native_agent_maps_device_doorbell_answer_and_close_frames() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    event_body = text.split("static int map_openwebnet_event", maxsplit=1)[1].split(
        "static void handle_udp_event",
        maxsplit=1,
    )[0]

    # Mode 4 (audio and video) or 2 (a unit without a camera), kinds 1 and 5 only.
    assert """media_mode_frame(msg, "*8*2#1#", '*')""" in event_body
    assert """media_mode_frame(msg, "*8*3#1#", '*')""" in event_body
    assert """media_mode_frame(msg, "*8*3#5#", '*')""" in event_body
    assert 'strcmp(msg, "*7*0*##") == 0' in event_body
    assert "static int parse_openwebnet_doorbell_press_event" in text
    assert 'const char *prefix = "*8*1#1#";' in text
    assert "parse_openwebnet_doorbell_press_event(msg)" in event_body
    assert 'strncmp(msg, "*8*1#1#4#"' not in event_body
    assert event_body.index("""media_mode_frame(msg, "*8*2#1#", '*')""") < event_body.index(
        'c300x_copy_string(type, type_len, "doorbell.pressed")'
    )
    assert event_body.index(
        'c300x_copy_string(type, type_len, "doorbell.view_requested")'
    ) < event_body.index("""media_mode_frame(msg, "*8*3#1#", '*')""")
    assert event_body.index(
        'c300x_copy_string(type, type_len, "doorbell.media.closed")'
    ) < event_body.index(
        "parse_openwebnet_doorbell_press_event(msg)"
    )


def test_native_agent_message_watch_mask_includes_file_modifications() -> None:
    text = (ROOT / "native_agent" / "src" / "message_store.c").read_text(encoding="utf-8")

    assert "#define C300X_MESSAGE_WATCH_MASK" in text
    assert "IN_MODIFY" in text.split("#define C300X_MESSAGE_WATCH_MASK", maxsplit=1)[1]


def test_native_agent_voicemail_signature_includes_video_playability_fields() -> None:
    text = (ROOT / "native_agent" / "src" / "message_store.c").read_text(encoding="utf-8")
    signature_body = text.split("unsigned long long voicemail_signature", maxsplit=1)[
        1
    ].split("void drain_inotify_events", maxsplit=1)[0]

    assert "&message->has_thumbnail" in signature_body
    assert "&message->has_video" in signature_body
    assert "message->video_mime_type" in signature_body
    assert "&message->video_size" in signature_body


def test_native_agent_memo_watch_tracks_incomplete_new_directories() -> None:
    text = (ROOT / "native_agent" / "src" / "message_store.c").read_text(encoding="utf-8")
    safe_name_body = text.split(
        "int safe_voicemail_entry_name",
        maxsplit=1,
    )[1].split("static const char *video_mime_type_for_name", maxsplit=1)[0]
    add_dirs_body = text.split(
        "static void voicemail_add_entry_dir_watches",
        maxsplit=1,
    )[1].split("void voicemail_refresh_watches", maxsplit=1)[0]
    refresh_body = text.split(
        "void voicemail_refresh_watches",
        maxsplit=1,
    )[1].split("void voicemail_close", maxsplit=1)[0]

    assert 'strcmp(name, ".") == 0 || strcmp(name, "..") == 0' in safe_name_body
    assert "safe_voicemail_entry_name(entry->d_name)" in add_dirs_body
    assert "path_is_directory(entry_dir)" in add_dirs_body
    assert "voicemail_add_watch(voicemail, entry_dir, 0)" in add_dirs_body
    assert "voicemail_add_entry_dir_watches(voicemail)" in refresh_body
    assert "snapshot.messages[index].dir_path" not in refresh_body


def test_native_agent_runtime_diagnostics_are_memory_only_until_requested() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    runtime = (ROOT / "native_agent/src/http_runtime.h").read_text(encoding="utf-8")
    diagnostics_body = text.rsplit("static void handle_diagnostics_get", maxsplit=1)[
        1
    ].split("static void handle_subscription_delete", maxsplit=1)[0]
    run_body = text.rsplit("int c300x_run", maxsplit=1)[1]

    assert "char last_wake_reason[64];" in runtime
    assert "runtime->loop_iterations++;" in run_body
    assert "runtime->poll_wakeups++;" in run_body
    assert "runtime->accepted_clients++;" in run_body
    assert '"api"' in run_body
    assert '"ui"' in run_body
    assert 'runtime_set_wake_reason(runtime, "mqtt")' in run_body
    assert "count_open_fds()" in diagnostics_body
    assert text.count("count_open_fds()") == 1
    assert '\\"open_fd_count\\":%d' in diagnostics_body
    assert "int video_media_running;" in diagnostics_body
    assert "video_media_running = (" in diagnostics_body
    assert '\\"video_rtsp_server_running\\":%s' in diagnostics_body
    assert (
        diagnostics_body.index('"\\"video_running\\":%s,"')
        < diagnostics_body.index('"\\"video_rtsp_server_running\\":%s,"')
        < diagnostics_body.index('"\\"video_media_starting\\":%s,"')
    )
    assert (
        diagnostics_body.index('video_media_running ? "true" : "false",')
        < diagnostics_body.index('video_status.running ? "true" : "false",')
    )
    assert '\\"video_bridge_active_threads\\":%d' in diagnostics_body


def test_native_agent_recent_event_diagnostics_are_heap_backed() -> None:
    text = (ROOT / "native_agent" / "src" / "http.c").read_text(encoding="utf-8")
    runtime = (ROOT / "native_agent/src/http_runtime.h").read_text(encoding="utf-8")
    recent_events_header = (ROOT / "native_agent" / "src" / "recent_events.h").read_text(
        encoding="utf-8"
    )
    recent_events_source = (ROOT / "native_agent" / "src" / "recent_events.c").read_text(
        encoding="utf-8"
    )
    runtime_struct = runtime.split("struct agent_runtime {", maxsplit=1)[1].split(
        "};",
        maxsplit=1,
    )[0]
    cleanup_body = text.rsplit("cleanup:", maxsplit=1)[1]

    assert "#include \"recent_events.h\"" in text
    assert "struct c300x_recent_events recent_events;" in runtime_struct
    assert "C300X_MAX_RECENT_EVENTS][C300X_RECENT_EVENT_LEN]" not in runtime_struct
    assert "char *items[C300X_RECENT_EVENTS_CAPACITY];" in recent_events_header
    assert "recent_event_copy(event_json)" in recent_events_source
    assert "free(events->items[0]);" in recent_events_source
    assert "c300x_recent_events_clear(&runtime->recent_events);" in cleanup_body
