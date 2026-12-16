/* Test transport for the complete OpenBeken host build. Firmware driver code
 * uses its usual UART, command, channel and lifecycle APIs without
 * substitutions. Requests are line-oriented; replies carry result, UART hex,
 * and 64 channels.
 */
#include "new_common.h"

#include "cJSON/cJSON.h"
#include "driver/drv_public.h"
#include "driver/drv_uart.h"
#include "littlefs/our_lfs.h"
#include "quicktick.h"
#include "selftest/selftest_local.h"
#include <errno.h>
#include <limits.h>

extern int g_bDoingUnitTestsNow;
extern int g_selfTestsMode;
void SIM_ClearOBK(const char *flashPath);
void SIM_ShutdownOBK(void);
void Sim_RunFrame(int frameTime);
void Main_ConnectToWiFiNow(void);

/* MQTT is the only native network service exposed by this test endpoint. */
int __wrap_HTTPServer_Start(void) { return 0; }
void __wrap_HTTPServer_RunQuickTick(void) {}

static unsigned int millisecondsToSecond = 1000;
static unsigned int reboots, accessPoints;
static bool network;

void __real_HAL_RebootModule(void);
int __real_HAL_SetupWiFiOpenAccessPoint(const char *ssid);

void __wrap_HAL_RebootModule(void) {
  reboots++;
  __real_HAL_RebootModule();
}

int __wrap_HAL_SetupWiFiOpenAccessPoint(const char *ssid) {
  accessPoints++;
  return __real_HAL_SetupWiFiOpenAccessPoint(ssid);
}

static void configuration(void) {
  mainConfig_t settings = g_cfg;
  cJSON *state = cJSON_CreateObject();
  cJSON *credentials = cJSON_CreateArray();
  char script[1024], *json;
  char normalized[sizeof(settings) * 2 + 1];
  lfs_file_t startup = {0};
  int size = -1;
  cJSON_AddItemToArray(credentials, cJSON_CreateBool(*CFG_GetWiFiSSID() != 0));
  cJSON_AddItemToArray(credentials, cJSON_CreateBool(*CFG_GetWiFiPass() != 0));
  cJSON_AddItemToArray(credentials, cJSON_CreateBool(*CFG_GetWiFiSSID2() != 0));
  cJSON_AddItemToArray(credentials, cJSON_CreateBool(*CFG_GetWiFiPass2() != 0));
  cJSON_AddItemToObject(state, "credentials", credentials);
  cJSON_AddNumberToObject(state, "reboots", reboots);
  cJSON_AddNumberToObject(state, "access_points", accessPoints);
  memset(settings.wifi_ssid, 0, sizeof(settings.wifi_ssid));
  memset(settings.wifi_pass, 0, sizeof(settings.wifi_pass));
#if ALLOW_SSID2
  memset(settings.wifi_ssid2, 0, sizeof(settings.wifi_ssid2));
  memset(settings.wifi_pass2, 0, sizeof(settings.wifi_pass2));
#endif
  settings.crc = 0;
  settings.changeCounter = 0;
  for (size_t i = 0; i < sizeof(settings); i++)
    sprintf(normalized + i * 2, "%02x", ((unsigned char *)&settings)[i]);
  cJSON_AddStringToObject(state, "settings", normalized);
  if (!lfs_file_open(&lfs, &startup, "autoexec.bat", LFS_O_RDONLY)) {
    int length = lfs_file_size(&lfs, &startup);
    if (length >= 0 && (size_t)length < sizeof(script))
      size = lfs_file_read(&lfs, &startup, script, length);
    lfs_file_close(&lfs, &startup);
    if (size >= 0 && size == length) {
      script[size] = 0;
      cJSON_AddStringToObject(state, "startup", script);
    } else {
      fprintf(stderr, "Failed to read bounded startup script\n");
      exit(2);
    }
  } else {
    cJSON_AddNullToObject(state, "startup");
  }
  json = cJSON_PrintUnformatted(state);
  printf("\nMIOT_STATE\t%s\n", json);
  free(json);
  cJSON_Delete(state);
}

static int seed_configuration(void) {
  const char *script = "startDriver MIoT\n"
                       "miotAllowNetworkReset 1\n"
                       "miotMap 2 1 1 bool 0 1 1\n"
                       "miotMap 2 5 2 int 1 100 1\n"
                       "miotMap 2 6 3 bool 0 1 1\n"
                       "miotMap 2 7 4 int 30 150 1 30\n";
  lfs_file_t startup = {0};
  int written;
  CFG_SetWiFiSSID("miot-test-primary");
  CFG_SetWiFiPass("primary-test-password");
  CFG_SetWiFiSSID2("miot-test-alternate");
  CFG_SetWiFiPass2("alternate-test-password");
  CFG_SetMQTTHost("mqtt.example.invalid");
  CFG_SetShortStartupCommand("echo retained-startup");
  CFG_Save_IfThereArePendingChanges();
  if (lfs_file_open(&lfs, &startup, "autoexec.bat",
                    LFS_O_WRONLY | LFS_O_CREAT | LFS_O_TRUNC))
    return -1;
  written = lfs_file_write(&lfs, &startup, script, strlen(script));
  if (lfs_file_close(&lfs, &startup) || written < 0 ||
      (size_t)written != strlen(script))
    return -1;
  return 0;
}

static void advance(unsigned int milliseconds) {
  if (network) {
    while (milliseconds) {
      unsigned int step = milliseconds < 10 ? milliseconds : 10;
      Sim_RunFrame(step);
      milliseconds -= step;
    }
    return;
  }
  while (milliseconds) {
    unsigned int step = milliseconds < 25 ? milliseconds : 25;
    if (step > millisecondsToSecond)
      step = millisecondsToSecond;
    g_timeMs += step;
    milliseconds -= step;
    millisecondsToSecond -= step;
    if (!millisecondsToSecond) {
      DRV_OnEverySecond();
      millisecondsToSecond = 1000;
    }
    DRV_RunQuickTick();
  }
}

static void reply(int result) {
  printf("\nMIOT_REPLY\t%d\t", result);
  while (SIM_UART_GetDataSize()) {
    printf("%02x", SIM_UART_GetByte(0));
    SIM_UART_ConsumeBytes(1);
  }
  printf("\t");
  for (int i = 0; i < CHANNEL_MAX; i++)
    printf("%s%d", i ? "," : "", CHANNEL_Get(i));
  printf("\n");
  fflush(stdout);
}

int main(int argc, char **argv) {
  char request[8192];
  g_bDoingUnitTestsNow = 1;
  g_selfTestsMode = 2;
  if (argc != 1 && argc != 2)
    return 2;
  SIM_ClearOBK(argc == 2 ? argv[1] : NULL);
  SVM_RunThreads(0);
  if (argc == 1)
    CMD_ExecuteCommand("lfs_format", 0);
  SIM_UART_InitReceiveRingBuffer(16384);
  reply(0);
  while (fgets(request, sizeof(request), stdin)) {
    int result = 0, channel, value;
    request[strcspn(request, "\r\n")] = 0;
    if (!strncmp(request, "uart ", 5)) {
      const char *p = request + 5;
      while (*p) {
        if (!p[1] || !isxdigit((unsigned char)p[0]) ||
            !isxdigit((unsigned char)p[1])) {
          result = -1;
          break;
        }
        UART_AppendByteToReceiveRingBuffer(hexbyte(p));
        p += 2;
      }
      DRV_RunQuickTick();
    } else if (!strncmp(request, "command ", 8)) {
      result = CMD_ExecuteCommand(request + 8, 0);
    } else if (sscanf(request, "channel %d %d", &channel, &value) == 2 &&
               channel >= 0 && channel < CHANNEL_MAX) {
      CHANNEL_Set(channel, value, 0);
    } else if (!strncmp(request, "advance ", 8)) {
      char *end;
      unsigned long elapsed;
      errno = 0;
      elapsed = strtoul(request + 8, &end, 10);
      if (!isdigit((unsigned char)request[8]) || *end || errno == ERANGE ||
          elapsed > UINT_MAX)
        result = -1;
      else
        advance((unsigned int)elapsed);
    } else if (!strncmp(request, "network ", 8)) {
      char trailing;
      int port;
      if (sscanf(request + 8, "%d%c", &port, &trailing) != 1 || port < 1 ||
          port > 65535) {
        result = -1;
      } else {
        /* Finish empty-flash AP startup before configuring the station. */
        if (!*CFG_GetWiFiSSID() && !Main_IsOpenAccessPointMode()) {
          for (int second = 0; second < 5; second++)
            Main_OnEverySecond();
        }
        CFG_SetWiFiSSID("miot-lab");
        CFG_SetMQTTHost("127.0.0.1");
        CFG_SetMQTTPort(port);
        CFG_SetMQTTClientId("miot-lab");
        CFG_SetMQTTUserName("");
        CFG_SetMQTTPass("");
        network = true;
        g_bDoingUnitTestsNow = 0;
        Main_ConnectToWiFiNow();
      }
    } else if (!strcmp(request, "configuration")) {
      configuration();
    } else if (!strcmp(request, "seed-configuration")) {
      result = seed_configuration();
    } else if (!strcmp(request, "main-second")) {
      Main_OnEverySecond();
    } else if (!strcmp(request, "snapshot")) {
      SIM_SaveFlashData("flash.bin");
    } else if (strcmp(request, "state")) {
      result = -1;
    }
    reply(result);
  }
  SIM_ShutdownOBK();
  return 0;
}
