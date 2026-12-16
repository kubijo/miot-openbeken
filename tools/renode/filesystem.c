// SPDX-License-Identifier: MIT
// Build a data-only startup filesystem with the contribution's own LittleFS.
#include "lfs.h"

#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct storage {
  unsigned char *data;
  size_t size;
};

void addLogAdv(int level, int feature, const char *format, ...) {
  (void)feature;
  if (level > LOG_WARN)
    return;
  va_list arguments;
  va_start(arguments, format);
  vfprintf(stderr, format, arguments);
  va_end(arguments);
  fputc('\n', stderr);
}

static int read_block(const struct lfs_config *config, lfs_block_t block,
                      lfs_off_t offset, void *buffer, lfs_size_t size) {
  struct storage *storage = config->context;
  size_t start = (size_t)block * config->block_size + offset;
  if (start > storage->size || size > storage->size - start)
    return LFS_ERR_IO;
  memcpy(buffer, storage->data + start, size);
  return 0;
}

static int program_block(const struct lfs_config *config, lfs_block_t block,
                         lfs_off_t offset, const void *buffer,
                         lfs_size_t size) {
  struct storage *storage = config->context;
  const unsigned char *input = buffer;
  size_t start = (size_t)block * config->block_size + offset;
  if (start > storage->size || size > storage->size - start)
    return LFS_ERR_IO;
  for (lfs_size_t index = 0; index < size; ++index) {
    unsigned char *byte = &storage->data[start + index];
    if ((*byte | input[index]) != *byte)
      return LFS_ERR_CORRUPT;
    *byte &= input[index];
  }
  return 0;
}

static int erase_block(const struct lfs_config *config, lfs_block_t block) {
  struct storage *storage = config->context;
  size_t start = (size_t)block * config->block_size;
  if (start > storage->size || config->block_size > storage->size - start)
    return LFS_ERR_IO;
  memset(storage->data + start, 0xFF, config->block_size);
  return 0;
}

static int sync_storage(const struct lfs_config *config) {
  (void)config;
  return 0;
}

static void check(int result, const char *operation) {
  if (result < 0) {
    fprintf(stderr, "%s failed: %d\n", operation, result);
    exit(EXIT_FAILURE);
  }
}

int main(int argc, char **argv) {
  if (argc != 4) {
    fputs("Expected startup script, output image, and partition size\n",
          stderr);
    return EXIT_FAILURE;
  }
  char *end = NULL;
  errno = 0;
  unsigned long capacity = strtoul(argv[3], &end, 0);
  if (errno || *end || capacity < 0x4000 || capacity > 0x200000 ||
      capacity % 4096) {
    fputs("Invalid filesystem partition size\n", stderr);
    return EXIT_FAILURE;
  }
  FILE *script = fopen(argv[1], "rb");
  if (!script)
    return EXIT_FAILURE;
  unsigned char input[65537];
  size_t length = fread(input, 1, sizeof(input), script);
  if (ferror(script) || length == 0 || length > 65536)
    return EXIT_FAILURE;
  if (fclose(script))
    return EXIT_FAILURE;

  struct storage storage = {.data = malloc(capacity), .size = capacity};
  if (!storage.data)
    return EXIT_FAILURE;
  memset(storage.data, 0xFF, storage.size);
  unsigned char read_buffer[16], program_buffer[16], lookahead_buffer[16],
      file_buffer[16];
  struct lfs_config config = {
      .context = &storage,
      .read = read_block,
      .prog = program_block,
      .erase = erase_block,
      .sync = sync_storage,
      .read_size = 1,
      .prog_size = 1,
      .block_size = 4096,
      .block_count = (lfs_size_t)(capacity / 4096),
      .block_cycles = 500,
      .cache_size = 16,
      .lookahead_size = 16,
      .read_buffer = read_buffer,
      .prog_buffer = program_buffer,
      .lookahead_buffer = lookahead_buffer,
  };
  const struct lfs_file_config file_config = {.buffer = file_buffer};
  lfs_t filesystem;
  lfs_file_t file;
  check(lfs_format(&filesystem, &config), "format");
  check(lfs_mount(&filesystem, &config), "mount");
  check(lfs_file_opencfg(&filesystem, &file, "autoexec.bat",
                         LFS_O_WRONLY | LFS_O_CREAT, &file_config),
        "open");
  int written = lfs_file_write(&filesystem, &file, input, (lfs_size_t)length);
  check(written, "write");
  if ((size_t)written != length)
    return EXIT_FAILURE;
  check(lfs_file_close(&filesystem, &file), "close");
  check(lfs_unmount(&filesystem), "unmount");
  check(lfs_mount(&filesystem, &config), "remount");
  check(lfs_file_opencfg(&filesystem, &file, "autoexec.bat", LFS_O_RDONLY,
                         &file_config),
        "reopen");
  unsigned char output[65537];
  int read = lfs_file_read(&filesystem, &file, output, sizeof(output));
  check(read, "readback");
  if ((size_t)read != length || memcmp(input, output, length))
    return EXIT_FAILURE;
  check(lfs_file_close(&filesystem, &file), "close readback");
  check(lfs_unmount(&filesystem), "unmount readback");

  FILE *image = fopen(argv[2], "wb");
  if (!image || fwrite(storage.data, 1, storage.size, image) != storage.size)
    return EXIT_FAILURE;
  free(storage.data);
  return fclose(image) ? EXIT_FAILURE : EXIT_SUCCESS;
}
