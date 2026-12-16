/* Exercise MIoT queue contention using real mutexes and deterministic
 * schedules. */
#include "new_common.h"

#include "driver/drv_public.h"
#include "driver/drv_uart.h"
#include "selftest/selftest_local.h"
#include <errno.h>
#include <pthread.h>
#include <time.h>

extern int g_bDoingUnitTestsNow, g_selfTestsMode;
void SIM_ClearOBK(const char *path);
void SIM_ShutdownOBK(void);

typedef enum { MAIN, PRODUCER, CONSUMER } Role;
typedef enum {
  IDLE,
  PRODUCER_LOCKED,
  CONSUMER_LOCKED,
  PRODUCER_DELAYED
} Schedule;
static _Thread_local Role role;
static pthread_mutex_t mutexes[64];
static int mutexCount, queueHandle;
static bool discovering;
static pthread_mutex_t scheduling = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static Schedule schedule;
static bool held, contended, released;
static commandResult_t producerResult;

static void require(bool ok, const char *message) {
  if (!ok) {
    fprintf(stderr, "FAIL: %s\n", message);
    exit(1);
  }
}

static struct timespec deadline(void) {
  struct timespec until;
  require(!clock_gettime(CLOCK_REALTIME, &until), "read clock");
  until.tv_sec += 2;
  return until;
}

/* Called with scheduling held; the fixed deadline also bounds spurious wakes.
 */
static void waitFor(const bool *flag, const char *message) {
  struct timespec until = deadline();
  while (!*flag)
    require(!pthread_cond_timedwait(&changed, &scheduling, &until), message);
}

static void pauseHere(void) {
  held = true;
  pthread_cond_broadcast(&changed);
  waitFor(&released, "scheduled thread was not released");
}

int __wrap_xSemaphoreCreateMutex(void) {
  require(mutexCount + 1 < 64, "mutex registry full");
  int handle = ++mutexCount;
  require(!pthread_mutex_init(&mutexes[handle], NULL), "initialize mutex");
  return handle;
}

int __wrap_xSemaphoreTake(int handle, int ticks) {
  require(handle > 0 && handle <= mutexCount, "invalid mutex handle");
  if (discovering) {
    require(!queueHandle || queueHandle == handle,
            "write acquired unexpected mutex");
    queueHandle = handle;
  }
  if (handle == queueHandle) {
    pthread_mutex_lock(&scheduling);
    if (schedule == PRODUCER_DELAYED && role == PRODUCER)
      pauseHere();
    if ((schedule == PRODUCER_LOCKED && role == CONSUMER) ||
        (schedule == CONSUMER_LOCKED && role == PRODUCER)) {
      /* The other thread must still own the mutex at this exact boundary. */
      require(pthread_mutex_trylock(&mutexes[handle]) == EBUSY,
              "competing thread did not hold the queue mutex");
      contended = true;
      pthread_cond_broadcast(&changed);
    }
    pthread_mutex_unlock(&scheduling);
  }
  struct timespec until = deadline();
  int result = ticks == 0 ? pthread_mutex_trylock(&mutexes[handle])
                          : pthread_mutex_timedlock(&mutexes[handle], &until);
  if (ticks != 0)
    require(!result, "mutex acquisition timed out (possible deadlock)");
  if (result)
    return 0;
  if (handle == queueHandle) {
    pthread_mutex_lock(&scheduling);
    if (schedule == PRODUCER_LOCKED && role == PRODUCER)
      pauseHere();
    pthread_mutex_unlock(&scheduling);
  }
  return 1;
}

int __wrap_xSemaphoreGive(int handle) {
  require(handle > 0 && handle <= mutexCount, "invalid unlock handle");
  if (handle == queueHandle) {
    pthread_mutex_lock(&scheduling);
    if (schedule == CONSUMER_LOCKED && role == CONSUMER)
      pauseHere();
    pthread_mutex_unlock(&scheduling);
  }
  require(!pthread_mutex_unlock(&mutexes[handle]), "unlock mutex");
  return 1;
}

/* No sockets or real Wi-Fi services are needed by this fixture. */
int __wrap_HTTPServer_Start(void) { return 0; }
void __wrap_HTTPServer_RunQuickTick(void) {}

static void command(const char *text) {
  require(CMD_ExecuteCommand(text, 0) == CMD_RES_OK, text);
}

static void receive(const char *text) {
  while (*text)
    UART_AppendByteToReceiveRingBuffer((unsigned char)*text++);
  DRV_RunQuickTick();
}

static void expect(const char *text) {
  while (*text) {
    require(SIM_UART_GetDataSize() > 0, "UART reply too short");
    require(SIM_UART_GetByte(0) == (unsigned char)*text++,
            "unexpected UART reply");
    SIM_UART_ConsumeBytes(1);
  }
  require(!SIM_UART_GetDataSize(), "unexpected trailing UART output");
}

static void configure(void) {
  command("startDriver MIoT");
  command("miotMap 2 1 1 bool 0 1 1");
  command("miotMap 2 5 2 int 1 100 1");
  command("miotMap 2 6 3 bool 0 1 1");
  command("miotMap 2 7 4 int 30 150 1 30");
  command("miotFan 1 2 3 4");
  receive("model test\rnet\r");
  expect("ok\runprov\r");
  receive(
      "get_down\rresult 2 1 0 true\rget_down\rresult 2 5 0 1\r"
      "get_down\rresult 2 6 0 false\rget_down\rresult 2 7 0 30\rget_down\r");
  expect(
      "down get_properties 2 1\rok\rdown get_properties 2 5\rok\r"
      "down get_properties 2 6\rok\rdown get_properties 2 7\rok\rdown none\r");
}

static void *produce(void *unused) {
  (void)unused;
  role = PRODUCER;
  producerResult = CMD_ExecuteCommand("miotSet 2 5 73", 0);
  return NULL;
}

static void *consume(void *unused) {
  (void)unused;
  role = CONSUMER;
  receive("get_down\r");
  return NULL;
}

static void arm(Schedule next) {
  schedule = next;
  held = contended = released = false;
}

static void waitHeld(void) {
  pthread_mutex_lock(&scheduling);
  waitFor(&held, "queue operation never reached the scheduled boundary");
  pthread_mutex_unlock(&scheduling);
}

static void release(bool contention) {
  pthread_mutex_lock(&scheduling);
  if (contention)
    waitFor(&contended,
            "competing operation never attempted queue acquisition");
  released = true;
  pthread_cond_broadcast(&changed);
  pthread_mutex_unlock(&scheduling);
}

static void readback(int speed) {
  char result[64];
  receive("result 2 5 0\rget_down\r");
  expect("ok\rdown get_properties 2 5\r");
  snprintf(result, sizeof(result), "result 2 5 0 %d\r", speed);
  receive(result);
  expect("ok\r");
}

int main(void) {
  pthread_t producer, consumer;
  g_bDoingUnitTestsNow = 1;
  g_selfTestsMode = 2;
  SIM_ClearOBK(NULL);
  SIM_UART_InitReceiveRingBuffer(8192);
  configure();
  discovering = true;
  command("miotSet 2 5 13");
  discovering = false;
  require(queueHandle != 0, "write did not acquire a queue mutex");

  arm(PRODUCER_LOCKED);
  require(!pthread_create(&producer, NULL, produce, NULL), "start producer");
  waitHeld();
  require(!pthread_create(&consumer, NULL, consume, NULL), "start consumer");
  release(true);
  pthread_join(producer, NULL);
  pthread_join(consumer, NULL);
  schedule = IDLE;
  require(producerResult == CMD_RES_OK, "replacement write rejected");
  expect("down set_properties 2 5 73\r");
  readback(73);
  receive("get_down\r");
  expect("down none\r");
  puts("PASS: replacement holds the queue until the consumer can copy it");

  command("miotSet 2 5 13");
  arm(CONSUMER_LOCKED);
  require(!pthread_create(&consumer, NULL, consume, NULL), "start consumer");
  waitHeld();
  require(!pthread_create(&producer, NULL, produce, NULL), "start producer");
  release(true);
  pthread_join(consumer, NULL);
  pthread_join(producer, NULL);
  schedule = IDLE;
  require(producerResult == CMD_RES_OK, "next write rejected");
  expect("down set_properties 2 5 13\r");
  readback(13);
  receive("get_down\r");
  expect("down set_properties 2 5 73\r");
  readback(73);
  receive("get_down\r");
  expect("down none\r");
  puts("PASS: dequeued write and its readback precede the next queued speed");

  arm(PRODUCER_DELAYED);
  require(!pthread_create(&producer, NULL, produce, NULL), "start producer");
  waitHeld();
  command("stopDriver MIoT");
  configure();
  release(false);
  pthread_join(producer, NULL);
  schedule = IDLE;
  require(producerResult == CMD_RES_ERROR,
          "old producer entered the restarted session");
  receive("get_down\r");
  expect("down none\r");
  discovering = true;
  command("miotSet 2 5 13");
  discovering = false;
  receive("get_down\r");
  expect("down set_properties 2 5 13\r");
  puts("PASS: restart rejects a waiting producer and preserves the mutex "
       "handle");
  SIM_ShutdownOBK();
  return 0;
}
