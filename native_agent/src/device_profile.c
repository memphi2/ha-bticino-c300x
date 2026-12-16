#include "device_profile.h"

#include <string.h>

static const struct c300x_device_names NAMES[] = {
    [C300X_DEVICE_MODEL_C300X] = {"C300X", "BTicino C300X", C300X_MDNS_SERVICE, "model=C300X"},
    [C300X_DEVICE_MODEL_C100X] = {"C100X", "BTicino C100X", C100X_MDNS_SERVICE, "model=C100X"},
};

/* Every firmware the agent was proven on. A firmware not listed gets no
 * camera catalog, no floor bell and no picture controls. */
static const struct station {
    enum c300x_device_model model;
    const char *firmware;
    const char *family;
    unsigned features;
} STATIONS[] = {
    {C300X_DEVICE_MODEL_C300X, "1.7.19", "1.7.x",
        C300X_STATION_CAMERA_CATALOG | C300X_STATION_FLOOR_BELL_ZIA | C300X_STATION_PICTURE_ADV7180},
    {C300X_DEVICE_MODEL_C300X, "2.0.2", "2.0.x",
        C300X_STATION_CAMERA_CATALOG | C300X_STATION_FLOOR_BELL_ZIA | C300X_STATION_PICTURE_EITHER},
    {C300X_DEVICE_MODEL_C300X, "3.0.6", "3.0.x",
        C300X_STATION_CAMERA_CATALOG | C300X_STATION_FLOOR_BELL_ZIA | C300X_STATION_PICTURE_EITHER},
    {C300X_DEVICE_MODEL_C100X, "1.5.8", "1.5.x",
        C300X_STATION_CAMERA_CATALOG | C300X_STATION_FLOOR_BELL_SHARK | C300X_STATION_PICTURE_TVP5150
        | C300X_STATION_MODULE_VIEWS},
};
#define STATIONS_END (STATIONS + sizeof(STATIONS) / sizeof(STATIONS[0]))

const struct c300x_device_names *c300x_device_names(void)
{
    return &NAMES[c300x_device_model() == C300X_DEVICE_MODEL_C100X
        ? C300X_DEVICE_MODEL_C100X : C300X_DEVICE_MODEL_C300X];
}

unsigned c300x_station_features(const char *model, const char *firmware)
{
    if (model == NULL || firmware == NULL) {
        return 0;
    }
    for (const struct station *station = STATIONS; station < STATIONS_END; station++) {
        if (strcmp(model, NAMES[station->model].model) == 0 && strcmp(firmware, station->firmware) == 0) {
            return station->features;
        }
    }
    return 0;
}

unsigned c300x_device_firmware_features(const char *firmware)
{
    return c300x_station_features(c300x_device_names()->model, firmware);
}

const char *c300x_device_firmware_family(const char *firmware)
{
    for (const struct station *station = STATIONS; station < STATIONS_END; station++) {
        if (strncmp(firmware, station->family, 4) == 0) {
            return station->family;
        }
    }
    return "unknown";
}
