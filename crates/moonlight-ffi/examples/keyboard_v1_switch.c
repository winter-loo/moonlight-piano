/* Offline client for the two calibrated packs in docs/audio/keyboard-package.md. */
#ifdef _MSC_VER
#define _CRT_SECURE_NO_WARNINGS
#endif
#include "../include/moonlight_keyboard_v1.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint8_t text[MLK_V1_MAX_PACK_BYTES + 1];

static size_t load(const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file) return 0;
    const size_t bytes = fread(text, 1, sizeof text, file);
    const int failed = ferror(file);
    if (fclose(file) || failed || bytes > MLK_V1_MAX_PACK_BYTES) return 0;
    return bytes;
}

static int check(int32_t actual, int32_t expected, int line) {
    if (actual == expected) return 1;
    fprintf(stderr, "line %d: expected %d, got %d\n", line, (int)expected, (int)actual);
    return 0;
}
#define REQUIRE(call, expected) do { \
    if (!check((call), (expected), __LINE__)) goto done; \
} while (0)

int main(int argc, char **argv) {
    if (argc != 7 || (strcmp(argv[1], "44100") && strcmp(argv[1], "48000"))) {
        fputs("usage: keyboard_v1_switch 44100|48000 first second gain1 gain2 out.f32le\n", stderr);
        return 1;
    }
    const uint32_t rate = (uint32_t)atoi(argv[1]);
    const uint32_t attack = rate / 20, release = attack * 7, fade_end = attack + rate / 40;
    const uint32_t total = rate / 2;
    const uint16_t endian = 1;
    if (*(const unsigned char *)&endian != 1 || sizeof(float) != 4) return 1;
    const float gain1 = strtof(argv[4], NULL), gain2 = strtof(argv[5], NULL);
    moonlight_keyboard_v1 *session = NULL;
    FILE *output = NULL;
    int failed = 1;
    size_t len = load(argv[2]);
    REQUIRE(moonlight_keyboard_v1_open(rate, 17, MLK_V1_LINE, text, len, gain1, &session), MLK_V1_OK);
    len = load(argv[3]);
    output = fopen(argv[6], "wbx");
    if (!output) goto done;
    for (uint32_t start = 0; start < total;) {
        if (start == attack) {
            REQUIRE(moonlight_keyboard_v1_prepare(session, text, len, gain2), MLK_V1_OK);
            REQUIRE(moonlight_keyboard_v1_state(session), MLK_V1_QUEUED);
        }
        uint32_t end = start + 128;
        if (end > total) end = total;
        if (start < attack && end > attack) end = attack;
        moonlight_keyboard_v1_event events[13];
        uint32_t count = 0;
        if (start == 0) {
            events[count++] = (moonlight_keyboard_v1_event){0, MLK_V1_SUSTAIN, 0, 0};
        } else if (start == attack || (start <= release && release < end)) {
            const uint32_t when = start == attack ? attack : release;
            for (uint32_t n = 60; n <= 72; ++n) {
                events[count++] = (moonlight_keyboard_v1_event){
                    when - start, when == attack ? MLK_V1_NOTE_ON : MLK_V1_NOTE_OFF,
                    n, (when == attack ? 80.f : 85.f) / 127.f
                };
            }
        }
        float left[128], right[128], stereo[256];
        REQUIRE(moonlight_keyboard_v1_render(session, start, end - start, events, count, left, right), MLK_V1_OK);
        REQUIRE(moonlight_keyboard_v1_state(session), end <= attack ? MLK_V1_IDLE :
            (end < fade_end ? MLK_V1_FADING : MLK_V1_APPLIED));
        for (uint32_t i = 0; i < end - start; ++i) {
            stereo[2*i] = left[i];
            stereo[2*i+1] = right[i];
        }
        const size_t samples = 2 * (end - start);
        if (fwrite(stereo, sizeof(float), samples, output) != samples) goto done;
        start = end;
    }
    REQUIRE(moonlight_keyboard_v1_collect(session), MLK_V1_OK);
    REQUIRE(moonlight_keyboard_v1_state(session), MLK_V1_IDLE);
    REQUIRE(moonlight_keyboard_v1_prepare(session, text, len, gain2), MLK_V1_UNCHANGED);
    failed = 0;
done:
    if (output && fclose(output)) failed = 1;
    if (moonlight_keyboard_v1_close(session) != MLK_V1_OK) failed = 1;
    return failed;
}
