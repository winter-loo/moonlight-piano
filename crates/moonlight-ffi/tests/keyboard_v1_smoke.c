/* Build against the native cdylib and pass fixtures/physical-keyboard/full-keyboard.mlpiano. */
#ifdef _MSC_VER
#define _CRT_SECURE_NO_WARNINGS
#endif
#include "../include/moonlight_keyboard_v1.h"
#include <stdio.h>
#include <string.h>

typedef moonlight_keyboard_v1_event event;
_Static_assert(sizeof(event) == 16 && offsetof(event, value) == 12, "event ABI");
_Static_assert(sizeof(float) == 4, "float32 required");
#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "check failed at line %d: %s\n", __LINE__, #test); \
    return 1; \
} } while (0)

static uint8_t pack[MLK_V1_MAX_PACK_BYTES + 1];

int main(int argc, char **argv) {
    CHECK(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    CHECK(file != NULL);
    size_t len = fread(pack, 1, sizeof(pack), file);
    CHECK(len > 0 && len <= MLK_V1_MAX_PACK_BYTES && !ferror(file));
    CHECK(fclose(file) == 0);

    moonlight_keyboard_v1 *s = NULL;
    const uint64_t start = UINT64_C(4294967361);
    const uint64_t seed = UINT64_C(12884901897);
    const uint8_t bad_utf8[] = {0xff};
    const uint8_t corrupt[] = "MOONLIGHT_PHYSICAL_KEYBOARD_V2\nsha256=bad\npayload";
    CHECK(moonlight_engine_abi_version() == 1);
    CHECK(moonlight_keyboard_v1_open(48000, seed, 99, pack, len, 1, &s) == MLK_V1_ROUTE);
    CHECK(moonlight_keyboard_v1_open(192001, seed, MLK_V1_PERFORMER_OMNI, pack, len, 1, &s) == MLK_V1_ROUTE);
    CHECK(moonlight_keyboard_v1_open(384001, seed, MLK_V1_LINE, pack, len, 1, &s) == MLK_V1_ROUTE);
    CHECK(moonlight_keyboard_v1_open(48000, seed, 0, NULL, len, 1, &s) == MLK_V1_POINTER);
    CHECK(moonlight_keyboard_v1_open(48000, seed, 0, pack, 0, 1, &s) == MLK_V1_PACK_LENGTH);
    CHECK(moonlight_keyboard_v1_open(48000, seed, 0, pack, len, 0, &s) == MLK_V1_GAIN);
    CHECK(s == NULL);
    CHECK(moonlight_keyboard_v1_open(48000, seed, MLK_V1_LINE, pack, len, 1, &s) == MLK_V1_OK);
    CHECK(s != NULL && moonlight_keyboard_v1_state(s) == MLK_V1_IDLE);
    CHECK(moonlight_keyboard_v1_prepare(s, pack, len, 1) == MLK_V1_UNCHANGED);
    CHECK(moonlight_keyboard_v1_prepare(s, pack, len, 0.75f) == MLK_V1_IN_PLACE_REQUIRED);

    float l[1200] = {1}, r[1200] = {1};
    event onset = {20, MLK_V1_NOTE_ON, 60, 0.8f};
    CHECK(moonlight_keyboard_v1_render(s, start, 64, &onset, 1, l, l + 1) == MLK_V1_POINTER);
    CHECK(moonlight_keyboard_v1_render(s, start, 64, NULL, 1, l, r) == MLK_V1_POINTER);
    CHECK(moonlight_keyboard_v1_render(s, start, 64, NULL, MLK_V1_MAX_EVENTS + 1, l, r) == MLK_V1_EVENT_COUNT);
    CHECK(moonlight_keyboard_v1_render(s, start, 0, NULL, 0, l, r) == MLK_V1_FRAME_COUNT);
    CHECK(moonlight_keyboard_v1_render(s, start, MLK_V1_MAX_FRAMES + 1, NULL, 0, l, r) == MLK_V1_FRAME_COUNT);
    CHECK(l[0] == 1 && r[0] == 1);
    CHECK(moonlight_keyboard_v1_render(s, UINT64_MAX - 63, 64, NULL, 0, l, r) == MLK_V1_CLOCK);
    CHECK(l[0] == 0 && r[0] == 0);
    CHECK(moonlight_keyboard_v1_render(s, start, 128, &onset, 1, l, r) == MLK_V1_OK);
    int audible = 0;
    for (int i = 0; i < 128; ++i) {
        if (i < 20) CHECK(l[i] == 0 && r[i] == 0);
        if (l[i] != 0 && r[i] != 0) audible = 1;
    }
    CHECK(audible);
    CHECK(moonlight_keyboard_v1_prepare(s, bad_utf8, sizeof(bad_utf8), 1) == MLK_V1_ENCODING);
    CHECK(moonlight_keyboard_v1_prepare(s, corrupt, sizeof(corrupt)-1, 1) == MLK_V1_CHECKSUM);
    CHECK(moonlight_keyboard_v1_prepare(s, pack, sizeof(pack), 1) == MLK_V1_PACK_LENGTH);
    CHECK(moonlight_keyboard_v1_state(s) == MLK_V1_IDLE);

    /* A distinct test instrument preserves the physical coefficients. */
    char *id = strstr((char *)pack, "instrument_id=development-88-v2");
    CHECK(id != NULL);
    id[strlen("instrument_id=")] = 'a';
    CHECK(moonlight_keyboard_v1_prepare(s, pack, len, 0.875f) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_cancel(s) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_prepare(s, pack, len, 0.875f) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_prepare(s, pack, len, 1) == MLK_V1_BUSY);
    event off = {5, MLK_V1_NOTE_OFF, 60, 0.5f};
    CHECK(moonlight_keyboard_v1_render(s, start+128, 64, &off, 1, l, r) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_state(s) == MLK_V1_QUEUED);
    event reversed[] = {onset, off};
    CHECK(moonlight_keyboard_v1_render(s, start+192, 64, reversed, 2, l, r) == MLK_V1_ORDER);
    CHECK(moonlight_keyboard_v1_render(s, start+192, 20, &onset, 1, l, r) == MLK_V1_OFFSET);
    CHECK(moonlight_keyboard_v1_state(s) == MLK_V1_QUEUED);
    CHECK(moonlight_keyboard_v1_render(s, start+192, 64, &onset, 1, l, r) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_state(s) == MLK_V1_FADING);
    CHECK(moonlight_keyboard_v1_cancel(s) == MLK_V1_NOT_QUEUED);
    CHECK(moonlight_keyboard_v1_collect(s) == MLK_V1_NOTHING_RETIRED);
    CHECK(moonlight_keyboard_v1_render(s, start+256, 1136, NULL, 0, l, r) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_state(s) == MLK_V1_APPLIED);
    CHECK(moonlight_keyboard_v1_collect(s) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_state(s) == MLK_V1_IDLE);
    CHECK(moonlight_keyboard_v1_prepare(s, pack, len, 0.875f) == MLK_V1_UNCHANGED);
    CHECK(moonlight_keyboard_v1_close(s) == MLK_V1_OK);
    CHECK(moonlight_keyboard_v1_close(NULL) == MLK_V1_OK);
    puts("native keyboard v1 C smoke passed");
    return 0;
}
