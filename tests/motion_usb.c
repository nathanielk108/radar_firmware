/* cc -std=c11 -Wall -Wextra -Werror -Iinclude tests/motion_usb.c \
 *    src/app/motion_usb.c -o /tmp/motion-usb && /tmp/motion-usb */
#include "app/motion_usb.h"
#include "platform/time.h"
#include "platform/usb.h"
#include "services/motion.h"
#include <assert.h>
#include <string.h>

typedef struct {
  motion_raw_sample_t rows[MOTION_QUEUE_CAPACITY];
  motion_stats_t stats;
  unsigned read;
} fake_imu_t;

static fake_imu_t imus[2];
static bool connected, busy, bmi_ready;
static uint32_t ms, us;
static char wire[16000];
static size_t used;

uint32_t time_ms(void) { return ms; }
uint32_t time_us(void) { return us; }
bool time_expired(uint32_t start, uint32_t duration) { return ms - start >= duration; }
bool usb_console_connected(void) { return connected; }
bool usb_console_write_bytes(const char *text, size_t length) {
  assert(connected && length >= 2 && !memcmp(text + length - 2, "\r\n", 2));
  if (busy)
    return false;
  assert(used + length < sizeof(wire));
  memcpy(wire + used, text, length);
  used += length;
  wire[used] = 0;
  return true;
}

bool motion_ready(motion_sensor_t id) { return id == MOTION_ISM330IS || bmi_ready; }
void motion_poll(void) {}
bool motion_get_stats(motion_sensor_t id, motion_stats_t *stats) {
  *stats = imus[id].stats;
  return true;
}
const motion_profile_t *motion_profile(motion_sensor_t id) {
  static const motion_profile_t profile[] = {
      {833, 61.0f, 8.75f}, {800, 2000000.0f / 32768.0f, 250000.0f / 32768.0f}};
  return &profile[id];
}
const motion_raw_sample_t *motion_peek(motion_sensor_t id) {
  fake_imu_t *q = &imus[id];
  return q->stats.queued ? &q->rows[q->read] : NULL;
}
void motion_pop(motion_sensor_t id) {
  fake_imu_t *q = &imus[id];
  assert(q->stats.queued);
  q->read = (q->read + 1U) % MOTION_QUEUE_CAPACITY;
  --q->stats.queued;
}

static void publish(unsigned id) {
  fake_imu_t *q = &imus[id];
  if (q->stats.queued == MOTION_QUEUE_CAPACITY) {
    motion_pop(id);
    ++q->stats.queue_overruns;
  }
  unsigned slot = (q->read + q->stats.queued++) % MOTION_QUEUE_CAPACITY;
  q->rows[slot] = (motion_raw_sample_t){
      .sequence = q->stats.drdy_events, .timestamp_us = us,
      .accel = {-32768, 0, 32767}, .gyro = {3, -4, 5}};
}
static void sample(unsigned id) {
  ++imus[id].stats.drdy_events;
  publish(id);
}
static void reset(void) {
  memset(imus, 0, sizeof(imus));
  used = ms = us = 0;
  wire[0] = 0;
  busy = false;
  connected = bmi_ready = true;
}
static void drain(void) {
  for (unsigned i = 0; motion_usb_active() && i < 1000; ++i) {
    ++ms;
    us += 1000;
    motion_usb_poll();
  }
  assert(!motion_usb_active());
}

static void wrap_and_stale(void) {
  reset();
  connected = false;
  assert(!motion_usb_begin(3));
  connected = true;
  bmi_ready = false;
  assert(!motion_usb_begin(3));
  bmi_ready = true;
  us = UINT32_MAX - 499U;
  ms = UINT32_MAX - 1U;
  imus[0].stats.drdy_events = UINT32_MAX - 2U;
  sample(0); /* Stale published sample. */
  ++imus[0].stats.drdy_events; /* An old IRQ has not published its sample yet. */
  assert(motion_usb_begin(3) && !motion_usb_begin(0));
  publish(0);
  us += 1000U;
  sample(0);
  sample(1);
  drain();
  assert(motion_usb_succeeded());
  assert(strstr(wire, "# imu_usb=1,start_us=4294966796,duration_ms=3\r\n") == wire);
  assert(strstr(wire, "# imu_profile=1,odr_hz=833,accel_ng_per_lsb=61000,gyro_udps_per_lsb=8750\r\n"));
  assert(strstr(wire, "# imu_profile=2,odr_hz=800,accel_ng_per_lsb=61035,gyro_udps_per_lsb=7629\r\n"));
  assert(strstr(wire, "# imu=1,0,500,-32768,0,32767,3,-4,5\r\n"));
  assert(!strstr(wire, "# imu=1,429496729"));
  assert(strstr(wire, "# imu_stats=1,sent=1,missed=0,overruns=0,errors=0\r\n"));
  assert(strstr(wire, "# imu_stats=2,sent=1,missed=0,overruns=0,errors=0\r\n"));
  assert(strstr(wire, "# imu_end=complete,end_us=3500\r\n"));
}

static void backpressure_and_tail(void) {
  reset();
  assert(motion_usb_begin(0));
  for (unsigned i = 0; i < 3; ++i)
    motion_usb_poll();
  busy = true;
  for (unsigned i = 0; i < 70; ++i) {
    sample(0);
    sample(1);
    motion_usb_poll();
  }
  ++imus[0].stats.drdy_events; /* One final valid sample is still in hardware. */
  ++imus[1].stats.drdy_events; /* The other final sample will be lost. */
  ++imus[1].stats.io_errors;
  motion_usb_end();
  publish(0);
  motion_usb_end(); /* Repeated end must preserve the original fence. */
  motion_usb_poll();
  for (unsigned i = 0; i < 90; ++i) {
    sample(0);
    sample(1);
  }
  busy = false;
  drain();
  assert(motion_usb_succeeded());
  assert(strstr(wire, "# imu=1,7,") && strstr(wire, "# imu=2,7,"));
  assert(strstr(wire, "# imu=1,71,") && !strstr(wire, "# imu=2,71,"));
  assert(!strstr(wire, "# imu=1,72,") && !strstr(wire, "# imu=2,72,"));
  assert(strstr(wire, "# imu_stats=1,sent=65,missed=0,overruns=6,errors=0\r\n"));
  assert(strstr(wire, "# imu_stats=2,sent=64,missed=1,overruns=6,errors=1\r\n"));
}

static void stop_and_failure(void) {
  reset();
  assert(motion_usb_begin(10));
  motion_usb_stop();
  drain();
  assert(!motion_usb_succeeded() && strstr(wire, "# imu_end=stopped,"));
  assert(motion_usb_begin(0));
  sample(0);
  motion_usb_end();
  drain();
  assert(!motion_usb_succeeded() && strstr(wire, "# imu_end=error,"));
  assert(motion_usb_begin(0));
  connected = false;
  motion_usb_poll();
  assert(!motion_usb_active() && !motion_usb_succeeded());
  connected = true;
  busy = true;
  assert(motion_usb_begin(0));
  motion_usb_poll();
  ms += 4999U;
  motion_usb_poll();
  assert(motion_usb_active());
  ++ms;
  motion_usb_poll();
  assert(!motion_usb_active() && !motion_usb_succeeded());
}

int main(void) {
  wrap_and_stale();
  backpressure_and_tail();
  stop_and_failure();
  return 0;
}
