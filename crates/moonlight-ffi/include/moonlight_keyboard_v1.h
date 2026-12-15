#ifndef MOONLIGHT_KEYBOARD_V1_H
#define MOONLIGHT_KEYBOARD_V1_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Stable legacy query. The v1 keyboard symbols are additive. */
uint32_t moonlight_engine_abi_version(void);

typedef struct moonlight_keyboard_v1 moonlight_keyboard_v1;

enum {
    MLK_V1_MAX_PACK_BYTES = 1048576,
    MLK_V1_MAX_FRAMES = 16384,
    MLK_V1_MAX_EVENTS = 256
};

/* All functions except state return one of these signed status codes. */
enum {
    MLK_V1_OK = 0,
    MLK_V1_UNCHANGED = 1,         /* identical text and trim */
    MLK_V1_NOT_QUEUED = 2,        /* cancellation lost or no request */
    MLK_V1_NOTHING_RETIRED = 3,   /* poll state before collecting again */
    MLK_V1_POINTER = -1,          /* null, misaligned, wrapped or overlapping */
    MLK_V1_PACK_LENGTH = -2,
    MLK_V1_ENCODING = -3,
    MLK_V1_ROUTE = -4,
    MLK_V1_GAIN = -5,
    MLK_V1_MODEL = -6,
    MLK_V1_CHECKSUM = -7,
    MLK_V1_INCOMPATIBLE = -8,
    MLK_V1_MANIFEST = -9,
    MLK_V1_ENGINE = -10,          /* cannot construct at this rate or pickup */
    MLK_V1_RESOURCE_LIMIT = -11,
    MLK_V1_BUSY = -12,            /* cancel queued work or collect after fade */
    MLK_V1_IN_PLACE_REQUIRED = -13, /* parameter change under the same ID */
    MLK_V1_FRAME_COUNT = -14,
    MLK_V1_EVENT_COUNT = -15,
    MLK_V1_CLOCK = -16,           /* exclusive block end exceeds UINT64_MAX */
    MLK_V1_OFFSET = -17,
    MLK_V1_ORDER = -18,
    MLK_V1_KIND = -19,
    MLK_V1_NOTE = -20,
    MLK_V1_VALUE = -21,
    MLK_V1_NONFINITE_OUTPUT = -22
};

enum {
    MLK_V1_IDLE = 0,
    MLK_V1_QUEUED = 1,
    MLK_V1_FADING = 2,
    MLK_V1_APPLIED = 3,
    MLK_V1_REJECTED = 4
};

enum {
    MLK_V1_LINE = 0,
    MLK_V1_PERFORMER_OMNI = 1,
    MLK_V1_INSIDE_OMNI = 2,
    MLK_V1_AUDIENCE_OMNI = 3,
    MLK_V1_PERFORMER_XY = 4,
    MLK_V1_INSIDE_XY = 5,
    MLK_V1_AUDIENCE_XY = 6
};

enum {
    MLK_V1_NOTE_ON = 1,
    MLK_V1_NOTE_OFF = 2,
    MLK_V1_RESET = 3,
    MLK_V1_SUSTAIN = 4,
    MLK_V1_UNISON_WIDTH = 5,
    MLK_V1_BOARD_COUPLING = 6,
    MLK_V1_SILENT_KEY_DOWN = 7,
    MLK_V1_SOSTENUTO = 8,
    MLK_V1_UNA_CORDA = 9
};

typedef struct {
    uint32_t frame_offset; /* 0 <= offset < frame_count, nondecreasing */
    uint32_t kind;
    uint32_t note;         /* MIDI 21..108 on keyed events, zero otherwise.
                              RESET also accepts 60 from the Web worklet. */
    float value;           /* normalized velocity/position/amount, width 0..2,
                              zero on reset and silent key depression */
} moonlight_keyboard_v1_event;

/* Control thread only, one owner. For every function each buffer must
   occupy one live contiguous allocation, be aligned and disjoint from the
   handle and other buffers. Do not mutate inputs or access outputs from
   another thread during a call. A non-null handle must be live and returned
   by open. Dangling pointers and insufficient storage cannot be detected.

   Borrow exactly 1..MLK_V1_MAX_PACK_BYTES of V1 or V2 UTF-8 with no NUL.
   The host supplies a fixed calibrated linear trim 0 < gain <= 1 for the
   chosen route. LINE accepts 8000..384000 Hz, pickups 8000..192000 Hz.
   The rate, seed and pickup remain fixed until close.
   Open writes a new owned handle only on success. */
int32_t moonlight_keyboard_v1_open(uint32_t rate, uint64_t seed, uint32_t capture,
    const uint8_t *bytes, size_t len, float gain, moonlight_keyboard_v1 **out);

/* A different instrument ID enters QUEUED. The first block after keys and
   pedals are up starts a 25 ms crossfade. Width and coupling automation
   defer it until RESET. Cancel only while queued. */
int32_t moonlight_keyboard_v1_prepare(moonlight_keyboard_v1 *session,
    const uint8_t *bytes, size_t len, float gain);
int32_t moonlight_keyboard_v1_cancel(moonlight_keyboard_v1 *session);

/* State returns IDLE through REJECTED, or MLK_V1_POINTER. After APPLIED or
   REJECTED collect frees the retired engine, returning OK or the rejection
   cause and restoring IDLE. This may run concurrently with render. */
int32_t moonlight_keyboard_v1_state(const moonlight_keyboard_v1 *session);
int32_t moonlight_keyboard_v1_collect(moonlight_keyboard_v1 *session);

/* Single callback owner only, no concurrent renders. start is the absolute
   frame of sample zero. Provide 1..MLK_V1_MAX_FRAMES writable float32 samples
   in each planar output and at most MLK_V1_MAX_EVENTS initialized events.
   A null events pointer is permitted only with event_count zero. Equal offsets
   preserve array order. Invalid pointers or counts leave buffers untouched.
   Other render errors silence the block. A failed incoming instrument
   still returns OK if the active one supplied the block. Check state for
   REJECTED and collect the failure on the control thread.
   No borrow survives the call. */
int32_t moonlight_keyboard_v1_render(moonlight_keyboard_v1 *session,
    uint64_t start, uint32_t frame_count, const moonlight_keyboard_v1_event *events,
    uint32_t event_count, float *left, float *right);

/* Stop and join audio first. On the control thread close a live session
   exactly once, then discard all copies. NULL is accepted as a no-op. */
int32_t moonlight_keyboard_v1_close(moonlight_keyboard_v1 *session);

#ifdef __cplusplus
}
#endif
#endif
