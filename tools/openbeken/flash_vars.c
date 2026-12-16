/* Exercise the BL602 flash-vars HAL with a file-backed EasyFlash boundary. */
#include "hal/hal_flashVars.h"
#include <easyflash.h>

#include <assert.h>

static const char *store;
static int initializations, reads, writes;

void addLogAdv(int level, int feature, const char *format, ...) {
  (void)level;
  (void)feature;
  (void)format;
}

EfErrCode easyflash_init(void) {
  initializations++;
  return EF_NO_ERR;
}

size_t ef_get_env_blob(const char *key, void *value, size_t capacity,
                       size_t *saved_length) {
  FILE *file;
  size_t length;
  assert(!strcmp(key, "OBK_FV"));
  assert(capacity == sizeof(FLASH_VARS_STRUCTURE));
  reads++;
  file = fopen(store, "rb");
  if (!file) {
    assert(errno == ENOENT);
    if (saved_length)
      *saved_length = 0;
    return 0;
  }
  length = fread(value, 1, capacity, file);
  assert(!ferror(file));
  assert(fgetc(file) == EOF);
  assert(!fclose(file));
  if (saved_length)
    *saved_length = length;
  return length;
}

EfErrCode ef_set_env_blob(const char *key, const void *value, size_t length) {
  FILE *file;
  assert(!strcmp(key, "OBK_FV"));
  assert(length == sizeof(FLASH_VARS_STRUCTURE));
  file = fopen(store, "wb");
  assert(file);
  assert(fwrite(value, 1, length, file) == length);
  assert(!fclose(file));
  writes++;
  return EF_NO_ERR;
}

static FLASH_VARS_STRUCTURE Seed(void) {
  FLASH_VARS_STRUCTURE expected;
  int i;
  memset(&expected, 0, sizeof(expected));
  expected.boot_count = expected.boot_success_count = 100;
  for (i = 0; i < MAX_RETAIN_CHANNELS; i++)
    expected.savedValues[i] = i * 111 - 500;
  expected.emetering.TotalConsumption = 123.5f;
  expected.emetering.TodayConsumpion = 2.25f;
  expected.emetering.YesterdayConsumption = 7.75f;
  expected.emetering.save_counter = 42;
  expected.emetering.ConsumptionHistory[0] = 13.5f;
  expected.emetering.ConsumptionHistory[1] = 19.25f;
  expected.emetering.ConsumptionResetTime = 1700000000;
  expected.emetering.reseved[0] = 17;
  expected.emetering.reseved[1] = 29;
  expected.emetering.reseved[2] = 31;
  expected.emetering.actual_mday = 23;
  expected.rgb[0] = 11;
  expected.rgb[1] = 123;
  expected.rgb[2] = 234;
  expected.len = sizeof(expected);
  return expected;
}

static void CheckSaved(const FLASH_VARS_STRUCTURE *expected) {
  FLASH_VARS_STRUCTURE saved;
  FILE *file = fopen(store, "rb");
  assert(file);
  assert(fread(&saved, 1, sizeof(saved), file) == sizeof(saved));
  assert(fgetc(file) == EOF);
  assert(!fclose(file));
  assert(!memcmp(&saved, expected, sizeof(saved)));
  assert(HAL_FlashVars_GetBootCount() == expected->boot_count);
  assert(HAL_FlashVars_GetBootFailures() ==
         expected->boot_count - expected->boot_success_count);
  assert(initializations == 1);
  assert(reads == 1);
}

static void Increase(FLASH_VARS_STRUCTURE *expected) {
  expected->boot_count++;
  HAL_FlashVars_IncreaseBootCount();
  CheckSaved(expected);
}

int main(int argc, char **argv) {
  FLASH_VARS_STRUCTURE expected;
  int i;
  assert(argc == 3);
  store = argv[2];
  memset(&expected, 0, sizeof(expected));
  if (!strcmp(argv[1], "empty")) {
    Increase(&expected);
    Increase(&expected);
    HAL_FlashVars_SaveBootComplete();
    expected.boot_success_count = expected.boot_count;
    CheckSaved(&expected);
    assert(writes == 3);
  } else if (!strcmp(argv[1], "reload-empty")) {
    expected.boot_count = expected.boot_success_count = 2;
    Increase(&expected);
  } else if (!strcmp(argv[1], "seeded")) {
    expected = Seed();
    ef_set_env_blob("OBK_FV", &expected, sizeof(expected));
    Increase(&expected);
    // The same repeated increment loop used by the software SafeMode command.
    for (i = 0; i <= RESTARTS_REQUIRED_FOR_SAFE_MODE; i++)
      Increase(&expected);
    assert(HAL_FlashVars_GetBootFailures() > RESTARTS_REQUIRED_FOR_SAFE_MODE);
  } else if (!strcmp(argv[1], "reload-seeded")) {
    expected = Seed();
    expected.boot_count += RESTARTS_REQUIRED_FOR_SAFE_MODE + 2;
    Increase(&expected);
    assert(HAL_FlashVars_GetBootFailures() > RESTARTS_REQUIRED_FOR_SAFE_MODE);
    HAL_FlashVars_SaveBootComplete();
    expected.boot_success_count = expected.boot_count;
    CheckSaved(&expected);
    assert(!HAL_FlashVars_GetBootFailures());
  } else if (!strcmp(argv[1], "after-complete")) {
    expected = Seed();
    expected.boot_count += RESTARTS_REQUIRED_FOR_SAFE_MODE + 3;
    expected.boot_success_count = expected.boot_count;
    Increase(&expected);
    assert(HAL_FlashVars_GetBootFailures() == 1);
  } else if (!strcmp(argv[1], "preloaded")) {
    expected = Seed();
    ef_set_env_blob("OBK_FV", &expected, sizeof(expected));
    assert(HAL_FlashVars_GetChannelValue(0) == expected.savedValues[0]);
    // Pending RAM-only retention must survive as well as the saved blob.
    HAL_FlashVars_SaveTotalConsumption(456.25f);
    expected.emetering.TotalConsumption = 456.25f;
    Increase(&expected);
    Increase(&expected);
  } else {
    assert(!"Unknown flash-vars scenario");
  }
  printf("PASS %s\n", argv[1]);
  return 0;
}
