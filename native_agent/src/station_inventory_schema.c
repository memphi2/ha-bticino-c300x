#include "station_inventory_schema.h"

#include <stddef.h>

/* GlobalModels::createObjects dispatches the archive by obj.id, not by
 * obj.cid (which may select a variant). List only archive instance readers;
 * alarm clocks and energy rates are in the separate settings document. */
static const struct inventory_class classes[] = {
    {1001, "scenario", RAW_WHERE}, {1002, "scenario_module", RAW_WHERE},
    {2001, "dimmer", RAW_WHERE}, {2002, "dimmer_100", RAW_WHERE}, {2003, "light", RAW_WHERE},
    {2004, "light_group", NO_ADDRESS}, {2009, "stair_light", NO_ADDRESS},
    {3000, "automation", RAW_WHERE}, {3001, "automation", RAW_WHERE}, {3002, "automation", RAW_WHERE},
    {3004, "contact", RAW_WHERE}, {3005, "automation_group", NO_ADDRESS},
    {3006, "automation_group", NO_ADDRESS}, {3007, "automation", RAW_WHERE}, {3008, "actuator", PLACE_WHERE},
    {3012, "automation", RAW_WHERE}, {3013, "automation", RAW_WHERE}, {3014, "automation_group", NO_ADDRESS},
    {4302, "hvac", NO_ADDRESS}, {4303, "hvac", RAW_WHERE}, {4305, "hvac", RAW_WHERE},
    {4307, "hvac", RAW_WHERE}, {4309, "hvac", RAW_WHERE},
    {6101, "circuit_breaker", RAW_WHERE}, {6102, "circuit_breaker", RAW_WHERE},
    {6103, "circuit_breaker", RAW_WHERE}, {6104, "load_monitor", RAW_WHERE}, {6105, "energy_meter", RAW_WHERE},
    {6111, "load_control", RAW_WHERE}, {6112, "load_control", RAW_WHERE},
    {8001, "thermostat", NO_ADDRESS}, {8003, "thermostat", RAW_WHERE},
    {8004, "temperature_probe", RAW_WHERE}, {8005, "temperature_probe", RAW_WHERE},
    {8006, "temperature_probe", RAW_WHERE}, {8007, "temperature_probe", RAW_WHERE},
    {8008, "temperature_probe", RAW_WHERE}, {8009, "temperature_probe", RAW_WHERE},
    {8010, "hvac_scenario", RAW_WHERE}, {8011, "hvac_command", NO_ADDRESS},
    {8012, "hvac_command", NO_ADDRESS}, {8013, "hvac_command", NO_ADDRESS},
    {8014, "hvac_scenario", RAW_WHERE}, {8015, "hvac_command", NO_ADDRESS},
    {8016, "hvac_command", NO_ADDRESS}, {8017, "hvac_command", NO_ADDRESS},
    {8101, "thermostat", NO_ADDRESS}, {9001, "scenario", NO_ADDRESS}, {9002, "scheduled_scenario", NO_ADDRESS},
    {10050, "outdoor_unit", PLACE_WHERE}, {10051, "vde_camera", PLACE_WHERE},
    {10052, "internal_intercom", PLACE_WHERE}, {10053, "external_intercom", PLACE_WHERE},
    {10054, "switchboard", PLACE_WHERE}, {10059, "pager", NO_ADDRESS}, {10061, "tvcc", PLACE_WHERE},
    {11001, "amplifier", RAW_WHERE}, {11002, "amplifier_group", NO_ADDRESS},
    {11003, "amplifier", RAW_WHERE}, {11004, "power_amplifier", RAW_WHERE},
    {11029, "amplifier", RAW_WHERE}, {11030, "amplifier_group", NO_ADDRESS},
    {11031, "power_amplifier", RAW_WHERE}, {11032, "radio_source", RAW_WHERE},
    {11033, "auxiliary_source", RAW_WHERE}, {11034, "multimedia_source", RAW_WHERE},
    {11035, "amplifier", RAW_WHERE},
    {13000, "alarm_zone", RAW_WHERE}, {13010, "alarm_scenario", NO_ADDRESS}, {13101, "alarm_auxiliary", RAW_WHERE},
    {16000, "multimedia_source", NO_ADDRESS}, {16001, "media_link", NO_ADDRESS}, {16002, "media_link", NO_ADDRESS},
    {16003, "media_link", NO_ADDRESS}, {16004, "media_link", NO_ADDRESS}, {16005, "media_link", NO_ADDRESS},
    {16006, "multimedia_source", NO_ADDRESS}, {16007, "multimedia_source", NO_ADDRESS},
    {16008, "multimedia_source", NO_ADDRESS}, {26001, "gateway", NO_ADDRESS},
};

static unsigned public_number(const char *id)
{
    if (!id || !*id) return 0;
    unsigned n = 0;
    for (; *id; id++) {
        if (*id < '0' || *id > '9' || n > 9999) return 0;
        n = n * 10 + (unsigned)(*id - '0');
    }
    return n;
}

const struct inventory_class *c300x_inventory_class(const char *id, unsigned parent)
{
    unsigned n = public_number(id);
    if (parent) {
        /* parseControlUnit99 and parseStandAloneSystem read nested obj/ist
         * for their probes; these are not free-standing top-level classes. */
        static const struct inventory_class zone = {8002, "temperature_probe", RAW_WHERE};
        static const struct inventory_class probe = {8102, "temperature_probe", RAW_WHERE};
        return parent == 8001 && n == zone.id ? &zone : parent == 8101 && n == probe.id ? &probe : NULL;
    }
    for (size_t i = 0; i < sizeof(classes)/sizeof(classes[0]); i++)
        if (n == classes[i].id) return &classes[i];
    return NULL;
}

int c300x_inventory_variant(unsigned id, const char *cid)
{
    if (!cid || !*cid) return 0;
    unsigned n = public_number(cid);
    if (n == id) return 0;
    if ((id == 10050 && n == 10060) || (id == 6105 && n >= 6106 && n <= 6110)
        || (id == 3002 && (n == 3008 || n == 3015)) || (id == 3004 && n == 3013)
        || ((id == 3000 || id == 3007) && (n == 3000 || n == 3001 || n == 3014 || n == 3016))
        || (id == 3005 && (n == 3014 || n == 3016))
        || ((id == 3012 || id == 3013) && n >= 3017 && n <= 3020)
        || (id == 3014 && (n == 3021 || n == 3022))
        || ((id == 2001 || id == 2002 || id == 2003) && n == 2004)) return (int)n;
    return -1;
}
