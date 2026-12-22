/* Only the open color light owns a wheel. The center is unsaturated white. */
struct light_color { bool enabled; int hue, saturation; };
static struct light_color wheel, next_wheel;
static lv_obj_t *wheel_marker;
static lv_image_dsc_t wheel_image;
/* The wheel never changes. Its pixels stay while the detail that drew it
 * remains open, across redraws, and go when another view replaces it. */
static int wheel_owner = -1;
enum { RADIUS = 98, SIDE = RADIUS * 2 + 1 };

static bool wheel_line(char *s)
{
    if (EQ(s, "-")) {
        next_wheel = (struct light_color){true, -1, 0};
        return true;
    }
    char *hue = strsep(&s, " ");
    if (!s || !digits(hue, 3) || !digits(s, 3) || atoi(hue) >= 360 || atoi(s) > 100)
        return false;
    next_wheel = (struct light_color){true, atoi(hue), atoi(s)};
    return true;
}

static struct light_color wheel_point(int x, int y)
{
    int h = x || y ? (int)lround(atan2(y, x) * 180 / M_PI) : 0;
    int sat = lround(hypot(x, y) * 100 / RADIUS);
    return (struct light_color){true, (h + 360) % 360, sat > 100 ? 100 : sat};
}

static void mark_color(struct light_color color)
{
    lv_obj_set_hidden(wheel_marker, color.hue < 0);
    if (color.hue < 0) return;
    double angle = color.hue * M_PI / 180;
    double r = RADIUS * color.saturation / 100.0;
    lv_obj_set_pos(wheel_marker, 243 - 13 + lround(r * cos(angle)),
                   180 - 13 + lround(r * sin(angle)));
    lv_obj_set_style_bg_color(wheel_marker,
        lv_color_hsv_to_rgb(color.hue, color.saturation, 100), 0);
}

static void pick_color(lv_event_t *e)
{
    if (waiting || detail < 0 || !lv_indev_active()) return;
    static bool tracking;
    lv_point_t point;
    lv_area_t box;
    lv_indev_get_point(lv_indev_active(), &point);
    lv_obj_get_coords(lv_event_get_target_obj(e), &box);
    int x = point.x - box.x1 - RADIUS, y = point.y - box.y1 - RADIUS;
    if (lv_event_get_code(e) == LV_EVENT_PRESSED)
        tracking = x*x + y*y <= RADIUS*RADIUS;
    if (!tracking) return;
    struct light_color chosen = wheel_point(x, y);
    mark_color(chosen);
    if (light_update(e, chosen.hue * 101 + chosen.saturation,
                     wheel.hue * 101 + wheel.saturation)) {
        if (printf("%d hs %d %d\n", detail, chosen.hue, chosen.saturation) < 0 || fflush(stdout))
            finish(8);
    }
}

/* Call once the previous view is gone, so no image still shows the pixels. */
static void release_wheel(void)
{
    if (!wheel_image.data || detail == wheel_owner) return;
    lv_image_cache_drop(&wheel_image);
    free((void *)wheel_image.data);
    wheel_image.data = NULL;
}

static bool color_picker(lv_obj_t *parent)
{
    if (!wheel_image.data) {
        uint32_t *pixels = calloc(SIDE * SIDE, sizeof *pixels);
        if (!pixels) return false;
        for (int y = -RADIUS; y <= RADIUS; y++)
            for (int x = -RADIUS; x <= RADIUS; x++) {
                if (x*x + y*y > RADIUS*RADIUS) continue;
                struct light_color c = wheel_point(x, y);
                pixels[(y + RADIUS) * SIDE + x + RADIUS] =
                    lv_color_to_u32(lv_color_hsv_to_rgb(c.hue, c.saturation, 100));
            }
        wheel_image = (lv_image_dsc_t){.header = {.magic = LV_IMAGE_HEADER_MAGIC,
            .cf = LV_COLOR_FORMAT_ARGB8888, .w = SIDE, .h = SIDE, .stride = SIDE * 4},
            .data = (const uint8_t *)pixels, .data_size = SIDE * SIDE * 4};
    }
    wheel_owner = detail;
    lv_obj_t *obj = lv_image_create(parent);
    lv_image_set_src(obj, &wheel_image);
    lv_obj_set_pos(obj, 243 - RADIUS, 180 - RADIUS);
    lv_obj_set_clickable(obj, true);
    lv_obj_set_press_lock(obj, true);
    lv_obj_add_event_cb(obj, pick_color, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(obj, pick_color, LV_EVENT_PRESSING, NULL);
    lv_obj_add_event_cb(obj, pick_color, LV_EVENT_RELEASED, NULL);
    wheel_marker = block(parent, 0, 0, 26, 26, WHITE, 13);
    lv_obj_set_style_border_width(wheel_marker, 3, 0);
    lv_obj_set_style_border_color(wheel_marker, lv_color_hex(BASE), 0);
    lv_obj_set_style_outline_width(wheel_marker, 2, 0);
    lv_obj_set_style_outline_color(wheel_marker, lv_color_hex(WHITE), 0);
    mark_color(wheel);
    return true;
}
