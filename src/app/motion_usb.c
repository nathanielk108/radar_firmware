#include "app/motion_usb.h"

#include "platform/time.h"
#include "platform/usb.h"
#include "services/motion.h"
#include <stdio.h>

#define SENSOR_COUNT 2U
#define TX_STALL_MS 5000U
#define TAIL_WAIT_MS 5U
#define SAMPLES_PER_POLL 4U

typedef struct {
  motion_stats_t initial, final;
  uint32_t sent, last_sequence;
  /* A full published queue plus the last edge still in the sensor registers. */
  motion_raw_sample_t tail[MOTION_QUEUE_CAPACITY + 1U];
  unsigned tail_read, tail_count;
} sensor_export_t;

static sensor_export_t sensors[SENSOR_COUNT];
static uint32_t started_us, ended_us, started_ms, duration, ended_ms, blocked_ms;
static unsigned header_index, stats_index, next_sensor;
static bool active, closing, stopped, success, blocked, tail_frozen;

bool motion_usb_active(void) { return active; }

bool motion_usb_succeeded(void) { return success; }

void motion_usb_abort(void) {
  active = false;
  success = false;
}

/* Called only with sequences separated by less than half the counter range.
 * Compare to the last consumed sequence so long sessions can cross rollover. */
static bool is_newer(uint32_t sequence, uint32_t previous) {
  uint32_t delta = sequence - previous;
  return delta != 0U && delta < 0x80000000U;
}

bool motion_usb_begin(uint32_t duration_ms) {
  if (active || !usb_console_connected() || !motion_ready(MOTION_ISM330IS) ||
      !motion_ready(MOTION_BMI323))
    return false;
  motion_poll();
  for (unsigned id = 0; id < SENSOR_COUNT; ++id)
    while (motion_peek(id))
      motion_pop(id);
  started_us = time_us();
  started_ms = time_ms();
  for (unsigned id = 0; id < SENSOR_COUNT; ++id) {
    sensor_export_t *s = &sensors[id];
    motion_get_stats(id, &s->initial);
    s->last_sequence = s->initial.drdy_events;
    s->tail_read = s->tail_count = 0U;
    s->sent = 0U;
  }
  duration = duration_ms;
  header_index = stats_index = next_sensor = 0U;
  closing = stopped = blocked = success = tail_frozen = false;
  active = true;
  return true;
}

/* Suppress a pre-session edge published after begin() took its baseline. */
static const motion_raw_sample_t *next_live(unsigned id) {
  const motion_raw_sample_t *sample;
  while ((sample = motion_peek(id)) != NULL) {
    if (is_newer(sample->sequence, sensors[id].last_sequence))
      break;
    motion_pop(id);
  }
  return sample;
}

/* Freeze pre-boundary samples before USB backpressure can evict them. Leave
 * post-boundary samples in the driver's queue. An IRQ at the boundary can
 * still publish on the next driver poll, so give it a short, bounded grace. */
static void collect_tail(void) {
  bool waiting = false;
  for (unsigned id = 0; id < SENSOR_COUNT; ++id) {
    sensor_export_t *s = &sensors[id];
    const motion_raw_sample_t *sample;
    while ((sample = next_live(id)) != NULL &&
           !is_newer(sample->sequence, s->final.drdy_events)) {
      if (s->tail_count < MOTION_QUEUE_CAPACITY + 1U)
        s->tail[s->tail_count++] = *sample;
      s->last_sequence = sample->sequence;
      motion_pop(id);
    }
    waiting |= !sample && s->last_sequence != s->final.drdy_events;
  }
  tail_frozen = !waiting || time_expired(ended_ms, TAIL_WAIT_MS);
}

void motion_usb_end(void) {
  if (!active || closing)
    return;
  closing = true;
  for (unsigned id = 0; id < SENSOR_COUNT; ++id)
    motion_get_stats(id, &sensors[id].final);
  ended_us = time_us();
  ended_ms = time_ms();
  collect_tail();
}

void motion_usb_stop(void) {
  if (active && !closing) {
    stopped = true;
    motion_usb_end();
  }
}

static bool write_line(const char *line, int length, size_t capacity) {
  if (length <= 0 || (size_t)length >= capacity) {
    motion_usb_abort();
    return false;
  }
  if (usb_console_write_bytes(line, (size_t)length)) {
    blocked = false;
    return true;
  }
  if (!blocked) {
    blocked = true;
    blocked_ms = time_ms();
  } else if (time_expired(blocked_ms, TX_STALL_MS)) {
    motion_usb_abort();
  }
  return false;
}

static void send_header(void) {
  char line[112];
  int length;
  if (!header_index) {
    length = snprintf(line, sizeof(line),
                      "# imu_usb=1,start_us=%lu,duration_ms=%lu\r\n",
                      (unsigned long)started_us, (unsigned long)duration);
  } else {
    const motion_profile_t *p = motion_profile(header_index - 1U);
    length = snprintf(line, sizeof(line),
                      "# imu_profile=%u,odr_hz=%u,accel_ng_per_lsb=%lu,"
                      "gyro_udps_per_lsb=%lu\r\n", header_index, (unsigned)p->odr_hz,
                      (unsigned long)(p->accel_ug_per_lsb * 1000.0f + 0.5f),
                      (unsigned long)(p->gyro_mdps_per_lsb * 1000.0f + 0.5f));
  }
  if (write_line(line, length, sizeof(line)))
    ++header_index;
}

static bool send_sample(unsigned id, const motion_raw_sample_t *sample) {
  char line[112];
  int length = snprintf(line, sizeof(line),
                        "# imu=%u,%lu,%lu,%d,%d,%d,%d,%d,%d\r\n", id + 1U,
                        (unsigned long)sample->sequence, (unsigned long)sample->timestamp_us,
                        sample->accel[0], sample->accel[1], sample->accel[2],
                        sample->gyro[0], sample->gyro[1], sample->gyro[2]);
  return write_line(line, length, sizeof(line));
}

static void send_footer(void) {
  char line[120];
  if (stats_index < SENSOR_COUNT) {
    const sensor_export_t *s = &sensors[stats_index];
    /* Reconcile against edges, including a final IRQ the driver could not
     * publish. Queue evictions are a separate, non-overlapping loss count. */
    uint32_t lost = s->final.drdy_events - s->initial.drdy_events - s->sent;
    uint32_t overruns = s->final.queue_overruns - s->initial.queue_overruns;
    if (overruns > lost)
      overruns = lost;
    uint32_t errors = s->final.io_errors - s->initial.io_errors;
    int length = snprintf(line, sizeof(line),
                          "# imu_stats=%u,sent=%lu,missed=%lu,overruns=%lu,errors=%lu\r\n",
                          stats_index + 1U, (unsigned long)s->sent,
                          (unsigned long)(lost - overruns), (unsigned long)overruns,
                          (unsigned long)errors);
    if (write_line(line, length, sizeof(line)))
      ++stats_index;
    return;
  }
  bool has_both = sensors[0].sent && sensors[1].sent;
  const char *result = stopped ? "stopped" : has_both ? "complete" : "error";
  int length = snprintf(line, sizeof(line), "# imu_end=%s,end_us=%lu\r\n",
                        result, (unsigned long)ended_us);
  if (write_line(line, length, sizeof(line))) {
    success = has_both && !stopped;
    active = false;
  }
}

void motion_usb_poll(void) {
  if (!active)
    return;
  if (!usb_console_connected()) {
    motion_usb_abort();
    return;
  }
  if (!closing && duration && time_expired(started_ms, duration))
    motion_usb_end();
  if (closing && !tail_frozen)
    collect_tail();
  if (header_index <= SENSOR_COUNT) {
    send_header();
    return;
  }
  unsigned empty = 0U;
  for (unsigned n = 0; n < SAMPLES_PER_POLL; ++n) {
    unsigned id = next_sensor;
    sensor_export_t *s = &sensors[id];
    const motion_raw_sample_t *sample = NULL;
    if (!closing)
      sample = next_live(id);
    else if (s->tail_read < s->tail_count)
      sample = &s->tail[s->tail_read];
    if (sample) {
      if (!send_sample(id, sample))
        return;
      ++s->sent;
      if (closing)
        ++s->tail_read;
      else {
        s->last_sequence = sample->sequence;
        motion_pop(id);
      }
      empty = 0U;
    } else {
      ++empty;
    }
    next_sensor = (id + 1U) % SENSOR_COUNT;
    if (empty == SENSOR_COUNT) {
      if (closing && tail_frozen)
        send_footer();
      return;
    }
  }
}
