/* Framed camera payloads share the existing authenticated panel stream. */
#include "direct_video.h"
#include <poll.h>
#include <signal.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include "src/libs/tjpgd/tjpgd.h"

struct picture {
    lv_image_dsc_t image;
    lv_obj_t *widget, *label;
    bool failed;
    int error;
};
static struct picture pictures[16];
static struct {
    int index, width, height, ratio;
    char codec;
    size_t size, received;
    unsigned char *data;
} payload;
static struct {
    bool decoded, fullscreen;
    pid_t pid;
    int fd, index, width, height, ratio;
    char codec;
    unsigned char *frame, *queue;
    size_t have, queued, capacity, offset;
    uint32_t last;
} video;

static void stop_decoder(void)
{
    if (video.decoded) dirty = rebuild = true;
    if (video.pid) {
        close(video.fd);
        if (waitpid(video.pid, NULL, WNOHANG) == 0) {
            kill(video.pid, SIGKILL);
            while (waitpid(video.pid, NULL, 0) < 0 && errno == EINTR) {
            }
        }
    }
    free(video.frame);
    free(video.queue);
    memset(&video, 0, sizeof video);
}

static void camera_reset(void)
{
    map_reset();
    stop_decoder();
    sound_state = 0;
    volume_open = false;
    talk_state = 0;
    for (int i = 0; i < 16; i++) {
        struct picture *p = &pictures[i];
        if (p->widget)
            lv_obj_delete(p->widget);
        lv_image_cache_drop(&p->image);
        free((void *)p->image.data);
        memset(p, 0, sizeof *p);
    }
}

static const char *picture_error(int error)
{
    switch (error) {
    case 1: return TR("No live source", "Keine Livequelle");
    case 2: return TR("Resolution too high", "Auflösung zu hoch");
    case 3: return TR("Unsupported codec", "Codec ungeeignet");
    case 4: return TR("No video track", "Keine Videospur");
    case 5: return TR("Stream timeout", "Zeitlimit erreicht");
    case 6: return TR("Disconnected", "Verbindung weg");
    case 7: return TR("Provider error", "Anbieterfehler");
    case 8: return TR("Stream ended", "Stream beendet");
    case 9: return TR("Live error", "Livebildfehler");
    default: return TR("No image", "Kein Bild");
    }
}

static void picture_label(struct picture *p)
{
    if (!p->label)
        return;
    bool live = !p->failed && video.decoded;
    const char *status = p->failed ? picture_error(p->error)
                       : live ? "LIVE"
                       : p->image.data ? TR("Preview", "Vorschau")
                       : detail >= 0 ? TR("Loading...", "Laden...") : TR("Open", "Ansehen");
    int color = p->failed ? PEACH : live ? GREEN : WHITE;
    if (!EQ(lv_label_get_text(p->label), status)) {
        if (detail >= 0) {
            int width = p->failed && p->error ? 260 : 132;
            lv_obj_t *pill = lv_obj_get_parent(p->label);
            lv_obj_set_width(pill, width);
            lv_obj_set_x(pill, 1024 - width - 14);
            lv_obj_set_width(p->label, width - 25);
        }
        lv_label_set_text(p->label, status);
        lv_obj_set_style_text_color(p->label, lv_color_hex(color), 0);
        lv_obj_set_style_bg_color(lv_obj_get_child(lv_obj_get_parent(p->label), 0), lv_color_hex(color), 0);
    }
}

static void picture_source(struct picture *p)
{
    if (!p->widget)
        return;
    if (p->image.data && !p->failed) {
        if (detail >= 0)
            lv_image_set_inner_align(p->widget,
                                     video.decoded ? LV_IMAGE_ALIGN_CENTER : LV_IMAGE_ALIGN_CONTAIN);
        lv_image_set_src(p->widget, &p->image);
        lv_obj_set_hidden(p->widget, false);
        lv_obj_invalidate(p->widget);
    } else
        lv_obj_set_hidden(p->widget, true);
    picture_label(p);
}

/* Pictures are opaque. Three colour bytes per pixel, in RGB888 byte order. */
static void show_picture(int index, int w, int h, unsigned char *bytes)
{
    struct picture *p = &pictures[index % 16];
    lv_image_cache_drop(&p->image);
    free((void *)p->image.data);
    int stride = w * 3;
    p->image = (lv_image_dsc_t){.header = {.magic = LV_IMAGE_HEADER_MAGIC,
                                           .cf = LV_COLOR_FORMAT_RGB888,
                                           .w = w,
                                           .h = h,
                                           .stride = stride},
                                .data = bytes,
                                .data_size = stride * h};
    p->failed = false;
    p->error = 0;
    picture_source(p);
}

static void camera_view(lv_obj_t *o, int i, int w, int h, bool full)
{
    struct picture *p = &pictures[i % 16];
    if (!full) {
        lv_obj_set_style_border_width(o, 0, 0);
        lv_obj_set_style_clip_corner(o, true, 0);
    }
    lv_obj_t *box = block(o, 0, 0, w, h, 0x141f2b, 0);
    symbol(box, w / 2 - 22, h / 2 - 30, 44, MUTED, EQ(tiles[i].domain,"visit") ? "person" : "camera");
    p->widget = lv_image_create(box);
    lv_obj_set_size(p->widget, w, h);
    lv_obj_set_clickable(p->widget, false);
    lv_image_set_inner_align(p->widget, full ? LV_IMAGE_ALIGN_CENTER : LV_IMAGE_ALIGN_COVER);
    if (full && video.fullscreen) {
        picture_source(p);
        return;
    }
    if (EQ(tiles[i].domain, "visit")) {
        struct tile *t = &tiles[i];
        int c = accent(t);
        lv_obj_t *band = block(box, 12, h - 62, w - 24, 50, 0x09111d, 18);
        lv_obj_set_style_bg_opa(band, LV_OPA_80, 0);
        symbol(band, 14, 13, 24, c, "person");
        heading(band, 50, 13, w - 238, t->name, F(20));
        center(band, w - 188, 14, 155, t->value, WHITE, F(18));
        lv_obj_t *status = block(box, w - 184, 16, 168, 36, 0x09111d, 18);
        lv_obj_set_style_bg_opa(status, LV_OPA_90, 0);
        block(status, 12, 14, 8, 8, c, 4);
        center(status, 22, 8, 140, t->status, c, F(16));
        if (!full && EQ(t->extra, "clip")) {
            lv_obj_t *play = block(box, w/2-30, h/2-34, 60, 60, BLUE, 30);
            center(play, 2, 16, 60, LV_SYMBOL_PLAY, BASE, F(24));
            click(play, toggle_visit, i);
        }
        p->label = NULL;
        picture_source(p);
        return;
    }
    if (!full && !tiles[i].style) {
        int bar = h > 300 ? 76 : 58;
        lv_obj_t *shade = block(box, 0, h - bar - 38, w, bar + 38, 0x070d16, 0);
        lv_obj_set_style_bg_grad_dir(shade, LV_GRAD_DIR_VER, 0);
        lv_obj_set_style_bg_grad_color(shade, lv_color_hex(0x070d16), 0);
        lv_obj_set_style_bg_main_opa(shade, LV_OPA_TRANSP, 0);
        lv_obj_set_style_bg_grad_opa(shade, LV_OPA_90, 0);
        int mid = h - bar / 2;
        symbol(box, 18, mid - 12, 24, BLUE, EQ(tiles[i].domain,"image") ? "image" : "camera");
        const lv_font_t *font = h > 300 ? F(24) : F(20);
        heading(box, 52, mid - font->line_height / 2, w - 120, tiles[i].name, font);
        lv_obj_t *play = block(box, w - 54, mid - 20, 40, 40, BLUE, 20);
        center(play, 2, 10, 40, EQ(tiles[i].domain,"image") ? LV_SYMBOL_PLUS : LV_SYMBOL_PLAY, 0x102331, F(16));
    }
    int pw = full ? 132 : 118;
    lv_obj_t *pill = block(box, w - pw - 14, 14, pw, 32, 0x101923, 16);
    lv_obj_set_style_bg_opa(pill, LV_OPA_80, 0);
    block(pill, 12, 12, 8, 8, WHITE, 4);
    p->label = center(pill, 20, 7, pw - 25, "", WHITE, F(16));
    picture_source(p);
}

struct decoder_profile { const char *plugins, *h264, *jpeg_input; };
#define VIDEO_PLUGINS(transform) "--gst-plugin-load=/usr/lib/gstreamer-1.0/libgstcoreelements.so," \
    "/usr/lib/gstreamer-1.0/libgstimxvpu.so,/usr/lib/gstreamer-1.0/" transform "," \
    "/usr/lib/gstreamer-1.0/libgstjpeg.so,/usr/lib/gstreamer-1.0/libgstvideoparsersbad.so"
static const struct decoder_profile legacy_video = {VIDEO_PLUGINS("libgstimxipu.so"), "imxvpudec", "image/jpeg"};
static const struct decoder_profile local_video = {
    VIDEO_PLUGINS("libgstimx2d.so") ",/usr/lib/gstreamer-1.0/libgstjpegformat.so",
    "imxvpudec_h264", "jpegparse"
};
static const struct decoder_profile *decoder = &legacy_video;

static bool start_socket_decoder(void)
{
    /* The station's VPU has no H.265 decoder. */
    if (video.codec == 'V')
        return false;
    int fds[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, fds))
        return false;
    pid_t parent = getpid(), pid = fork();
    if (!pid) {
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent)
            _exit(1);
        close(fds[0]);
        int space = 2 * 1024 * 1024;
        setsockopt(fds[1], SOL_SOCKET, SO_SNDBUF, &space, sizeof space);
        if (dup2(fds[1], 0) < 0 || dup2(fds[1], 3) < 0)
            _exit(1);
        int null = open("/dev/null", O_WRONLY);
        if (null < 0 || dup2(null, 1) < 0 || dup2(null, 2) < 0)
            _exit(1);
        long limit = sysconf(_SC_OPEN_MAX);
        for (int i = 4; i < limit && i < 65536; i++)
            close(i);
        setenv("GST_REGISTRY", "/dev/null", 1);
        setenv("GST_REGISTRY_UPDATE", "no", 1);
        setenv("GST_REGISTRY_FORK", "no", 1);
        setenv("GST_PLUGIN_SYSTEM_PATH_1_0", "", 1);
        setenv("GST_PLUGIN_PATH_1_0", "", 1);
        /* The VPU decodes H.264, the IPU scales and converts to the four
         * bytes per pixel present_video() reads: blue, green, red, padding. */
        char caps[64];
        snprintf(caps, sizeof caps, "video/x-raw,format=BGRx,width=%d,height=%d", video.width,
                 video.height);
        const char *parse = video.codec == 'J' ? decoder->jpeg_input : "h264parse";
        execl("/usr/bin/gst-launch-1.0", "gst-launch-1.0", "-q",
              decoder->plugins,
              "fdsrc", "fd=0", "blocksize=65536", "!", parse, "!",
              video.codec == 'J' ? "jpegdec" : decoder->h264, "!", "imxipuvideotransform", "!", caps,
              "!",
              /* Drop stale decoded frames before the blocking socket write.
               * Keep compressed reference pictures and partial writes intact. */
              "queue", "max-size-buffers=1", "leaky=downstream", "!",
              "fdsink", "fd=3", "sync=false", "enable-last-sample=false", (char *)NULL);
        _exit(1);
    }
    close(fds[1]);
    if (pid < 0) {
        close(fds[0]);
        return false;
    }
    video.pid = pid;
    video.fd = fds[0];
    return true;
}

enum { VIDEO_MAX_WIDTH = 1024, VIDEO_MAX_HEIGHT = 576 };

static size_t video_frame_bytes(int width, int height)
{
    if (width <= 0 || width > VIDEO_MAX_WIDTH || height <= 0 || height > VIDEO_MAX_HEIGHT)
        return 0;
    return (size_t)width * height * 4;
}

static bool start_decoder(void)
{
    video.index = payload.index;
    video.width = payload.width;
    video.height = payload.height;
    video.ratio = payload.ratio;
    video.codec = payload.codec;
    video.last = lv_tick_get();
    return start_socket_decoder();
}

static void camera_error(int index)
{
    stop_decoder();
    struct picture *p = &pictures[index % 16];
    p->failed = true;
    picture_source(p);
}

void live_wait(unsigned delay)
{
    struct pollfd fds[] = {{disconnected ? 3 : 0, POLLIN, 0},
                           {video.pid ? video.fd : -1, POLLIN | (video.queued ? POLLOUT : 0), 0}};
    poll(fds, 2, delay);
}

static void present_video(void)
{
    int w = video.width, h = video.height;
    struct video_rect rect = video_rect(video.ratio);
    int dw = rect.w, dh = rect.h;
    /* LVGL draws synchronously on this thread. Keep the scaled image in place. */
    struct picture *p = &pictures[video.index % 16];
    bool reuse = p->image.data && !p->failed && p->image.header.cf == LV_COLOR_FORMAT_RGB888 &&
                 p->image.header.w == (unsigned)dw &&
                 p->image.header.h == (unsigned)dh;
    /* Scaled frames are opaque. Keep the three colour bytes, skip padding. */
    size_t stride = dw * 3;
    unsigned char *pixels = reuse ? (unsigned char *)p->image.data : malloc(stride * dh);
    if (!pixels)
        return;
    int columns[1024];
    for (int x = 0; x < dw; x++)
        columns[x] = (x * w / dw) * 4;
    int previous = -1;
    for (int y = 0; y < dh; y++) {
        int source = y * h / dh;
        unsigned char *dst = pixels + y * stride;
        if (source == previous) {
            memcpy(dst, dst - stride, stride);
            continue;
        }
        previous = source;
        const unsigned char *row = video.frame + (size_t)source * w * 4;
        for (int x = 0; x < dw; x++)
            memcpy(dst + 3 * x, row + columns[x], 3);
    }
    if (!video.decoded) {
        video.decoded = true;
        dirty = rebuild = true;
    }
    if (reuse) {
        lv_image_cache_drop(&p->image);
        if (p->widget)
            lv_obj_invalidate(p->widget);
    } else
        show_picture(video.index, dw, dh, pixels);
}

static bool flush_video_queue(void)
{
    if (video.queued) {
        ssize_t sent = send(video.fd, video.queue + video.offset, video.queued, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (sent > 0) {
            video.queued -= sent;
            video.offset = video.queued ? video.offset + sent : 0;
            if (!video.queued && video.capacity > 128 * 1024) {
                free(video.queue);
                video.queue = NULL;
                video.capacity = 0;
            }
        } else if (sent < 0 && errno != EAGAIN && errno != EINTR)
            return false;
    }
    return true;
}

static void decoder_error(int index, const char *reason)
{
    camera_error(index);
    printf("CAMERA_ERROR %s\n", reason);
    fflush(stdout);
}

static void camera_tick(void)
{
    if (!video.pid)
        return;
    if (!flush_video_queue())
        return decoder_error(video.index, "write");
    size_t size = video_frame_bytes(video.width, video.height);
    if (!size || video.have >= size)
        return decoder_error(video.index, "format");
    if (!video.frame && !(video.frame = malloc(size)))
        return decoder_error(video.index, "memory");
    uint32_t start = lv_tick_get();
    for (int i = 0; i < 64; i++) {
        ssize_t got = recv(video.fd, video.frame + video.have, size - video.have, MSG_DONTWAIT);
        if (got < 0 && (errno == EAGAIN || errno == EINTR)) {
            if (video.have && lv_tick_elaps(start) < 8) {
                struct pollfd read_fd = {video.fd, POLLIN, 0};
                if (poll(&read_fd, 1, 1) > 0)
                    continue;
            }
            break;
        }
        if (got <= 0)
            return decoder_error(video.index, got ? "read" : "eof");
        video.have += got;
        if (video.have == size) {
            present_video();
            video.have = 0;
            video.last = lv_tick_get();
            break;
        }
    }
    if (lv_tick_elaps(video.last) >= 6000)
        decoder_error(video.index, video.have ? "short" : "stall");
}

/* A non-null result identifies the first failure without exposing socket data. */
static const char *send_video(const unsigned char *data, size_t size)
{
    if (!video.queued) {
        ssize_t sent = send(video.fd, data, size, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (sent > 0) {
            if ((size_t)sent == size)
                return NULL;
            data += sent;
            size -= sent;
        } else if (sent < 0 && errno != EAGAIN && errno != EINTR)
            return "write";
    }
    size_t needed = video.queued + size;
    if (needed > 2 * 1024 * 1024)
        return "queue";
    if (video.offset && video.offset + needed > video.capacity) {
        memmove(video.queue, video.queue + video.offset, video.queued);
        video.offset = 0;
    }
    if (needed > video.capacity) {
        size_t capacity = 16384;
        while (capacity < needed)
            capacity *= 2;
        unsigned char *queue = realloc(video.queue, capacity);
        if (!queue)
            return "memory";
        video.queue = queue;
        video.capacity = capacity;
    }
    memcpy(video.queue + video.offset + video.queued, data, size);
    video.queued = needed;
    return NULL;
}

struct still {
    const unsigned char *data;
    size_t size, read;
    unsigned char *pixels;
    int width;
};

static size_t still_input(JDEC *jd, uint8_t *buffer, size_t n)
{
    struct still *s = jd->device;
    n = LV_MIN(n, s->size - s->read);
    if (buffer)
        memcpy(buffer, s->data + s->read, n);
    s->read += n;
    return n;
}

/* TJpgDec writes blue, green and red, the byte order of RGB888. */
static int still_output(JDEC *jd, void *bitmap, JRECT *rect)
{
    struct still *s = jd->device;
    size_t row = (rect->right - rect->left + 1) * 3;
    const unsigned char *from = bitmap;
    for (int y = rect->top; y <= rect->bottom; y++, from += row)
        memcpy(s->pixels + ((size_t)y * s->width + rect->left) * 3, from, row);
    return 1;
}

/* HA sends camera stills as baseline JPEG of the announced size. */
static unsigned char *decode_still(int w, int h)
{
    static uint8_t work[4096];
    struct still s = {payload.data, payload.size, 0, NULL, w};
    JDEC jd;
    if (jd_prepare(&jd, still_input, work, sizeof work, &s) != JDR_OK || jd.width != w ||
        jd.height != h || !(s.pixels = malloc((size_t)w * h * 3)))
        return NULL;
    if (jd_decomp(&jd, still_output, 0) == JDR_OK)
        return s.pixels;
    free(s.pixels);
    return NULL;
}

static void board_failed(void)
{
    camera_reset();
    board_error = rebuild = dirty = true;
}

static void camera_packet(void)
{
    int i = payload.index;
    if (payload.codec == 'B') {
        if (page != board || i != first_slot(page) || (detail >= 0 && !map_active) || waiting) return;
        unsigned char *pixels = decode_still(988, 424);
        if (!pixels) {
            board_failed();
            return;
        }
        board_error = false;
        if (map_active) map_frame(payload.ratio,pixels);
        else {
            board_serial = payload.ratio;
            show_picture(i, 988, 424, pixels);
        }
        return;
    }
    if (waiting || slot_page(i) != page || (detail >= 0 && detail != i) ||
        !PICTURE(tiles[i].domain) || unavailable(&tiles[i]))
        return;
    if (payload.codec == 'E') {
        pictures[i % 16].error = payload.ratio;
        camera_error(i);
        return;
    }
    if (payload.codec == 'P') {
        if (detail < 0 && (payload.width > 400 || payload.height > 180))
            return;
        stop_decoder();
        unsigned char *pixels = decode_still(payload.width, payload.height);
        if (!pixels) {
            pictures[i % 16].error = 0;
            return camera_error(i);
        }
        show_picture(i, payload.width, payload.height, pixels);
        return;
    }
    if ((!EQ(tiles[i].domain, "camera") && !playing_visit) || detail != i || pictures[i % 16].failed)
        return;
    if (!video.pid && !start_decoder())
        return decoder_error(i, "start");
    if (video.width != payload.width || video.height != payload.height || video.codec != payload.codec)
        return decoder_error(i, "format");
    const char *error = send_video(payload.data,payload.size);
    if (error)
        decoder_error(i, error);
}

static bool camera_line(char *s)
{
    int i, w, h, n, ratio;
    char codec, end;
    if (sscanf(s, "%%%3d %c %4d %4d %6d %7d%c", &i, &codec, &w, &h, &ratio, &n, &end) != 6 ||
        i < 0 || i >= COUNT || !strchr("BEHPVJ", codec) || n < 0 || n > 2097152 || w < 0 || h < 0 ||
        w > VIDEO_MAX_WIDTH || h > VIDEO_MAX_HEIGHT)
        return false;
    if (codec == 'B' && (w != 988 || h != 424 || i>=POWER_BASE || i!=first_slot(slot_page(i)))) return false;
    if (strchr("HVJ", codec) && (ratio < 1000 || ratio > 100000 || w % 16 || h % 16))
        return false;
    payload.ratio = ratio;
    payload.index = i;
    payload.width = w;
    payload.height = h;
    payload.codec = codec;
    if (codec == 'E') {
        if (n)
            return false;
        camera_packet();
        return true;
    }
    if (!w || !h || !n)
        return false;
    payload.size = n;
    payload.received = 0;
    payload.data = malloc(n);
    return payload.data != NULL;
}
