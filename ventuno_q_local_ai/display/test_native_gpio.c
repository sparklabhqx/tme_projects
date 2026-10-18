/* Offline syscall/protocol tests: never open a real device. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/gpio.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static unsigned int current, states[65536], masks[65536];
static unsigned int writes, closes, requests, fail_write;
static int wrong_chip, busy;
static struct gpio_v2_line_request captured;
static int fake_open(const char *path, int flags, ...)
{
    assert(strcmp(path, "/fake") == 0);
    assert(flags & O_CLOEXEC);
    return 9;
}
static int fake_close(int fd) { assert(fd == 9); closes++; return 0; }
static int fake_ioctl(int fd, unsigned long command, ...)
{
    va_list args;
    va_start(args, command);
    void *argument = va_arg(args, void *);
    va_end(args);
    if (command == GPIO_GET_CHIPINFO_IOCTL) {
        assert(fd == 9);
        struct gpiochip_info *info = argument;
        strcpy(info->label, wrong_chip ? "wrong" : "f100000.pinctrl");
        info->lines = 200;
    } else if (command == GPIO_V2_GET_LINE_IOCTL) {
        assert(fd == 9);
        requests++;
        captured = *(struct gpio_v2_line_request *)argument;
        if (busy) { errno = EBUSY; return -1; }
        ((struct gpio_v2_line_request *)argument)->fd = 17;
    } else if (command == GPIO_V2_LINE_SET_VALUES_IOCTL) {
        assert(fd == 17);
        struct gpio_v2_line_values *values = argument;
        if (fail_write && writes + 1 == fail_write) { errno = EIO; return -1; }
        assert(writes < 65536);
        current = (current & ~values->mask) | (values->bits & values->mask);
        states[writes] = current;
        masks[writes++] = values->mask;
    } else { assert(!"unexpected ioctl"); }
    return 0;
}
#define open fake_open
#define close fake_close
#define ioctl fake_ioctl
#include "native_gpio.c"

int main(void)
{
    assert(lcd_gpio_abi() == 1);
    assert(lcd_gpio_open("/fake") == 17);
    assert(closes == 1 && requests == 1);
    const unsigned int expected[5] = {26, 27, 28, 106, 107};
    assert(memcmp(captured.offsets, expected, sizeof(expected)) == 0);
    assert(captured.num_lines == 5);
    assert(strcmp(captured.consumer, "ventuno-lcd") == 0);
    assert(captured.config.flags == GPIO_V2_LINE_FLAG_OUTPUT);
    assert(captured.config.num_attrs == 1);
    assert(captured.config.attrs[0].attr.id == GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES);
    assert(captured.config.attrs[0].attr.values == 28);
    assert(captured.config.attrs[0].mask == 31);
    wrong_chip = 1;
    assert(lcd_gpio_open("/fake") == -1 && errno == ENODEV);
    assert(closes == 2 && requests == 1);
    wrong_chip = 0; busy = 1;
    assert(lcd_gpio_open("/fake") == -1 && errno == EBUSY);
    assert(closes == 3 && requests == 2);

    unsigned char bytes[256];
    for (unsigned int i = 0; i < 256; ++i) bytes[i] = i;
    current = 24; /* DC/RESET high, CS low, data/clock low */
    assert(lcd_gpio_write(17, bytes, sizeof(bytes)) == 0);
    assert(writes == 256 * 16);
    for (unsigned int i = 0; i < 256; ++i) {
        unsigned int result = 0;
        for (unsigned int bit = 0; bit < 8; ++bit) {
            unsigned int low = states[i * 16 + bit * 2];
            unsigned int high = states[i * 16 + bit * 2 + 1];
            assert(!(low & 2) && (high & 2));
            assert((low & 1) == (high & 1));
            assert((low & 28) == 24 && (high & 28) == 24);
            assert(!(masks[i * 16 + bit * 2] & ~3));
            assert(masks[i * 16 + bit * 2 + 1] == 2);
            result = (result << 1) | (high & 1);
        }
        assert(result == i);
    }
    /* New chunks must explicitly establish data even when the old bit differs. */
    writes = 0; current = 25;
    assert(lcd_gpio_write(17, (unsigned char[]){0}, 1) == 0);
    assert((states[0] & 1) == 0 && masks[0] == 3);
    assert(lcd_gpio_set(17, 32, 0) == -1 && errno == EINVAL);
    assert(lcd_gpio_set(17, 1, 2) == -1 && errno == EINVAL);
    assert(lcd_gpio_write(17, NULL, 1) == -1 && errno == EINVAL);
    assert(lcd_gpio_write(17, bytes, 4097) == -1 && errno == EINVAL);
    writes = 0; fail_write = 7;
    assert(lcd_gpio_write(17, bytes, 1) == -1 && errno == EIO);
    assert(writes == 6); /* Stop at the first failed edge, do not continue. */
    puts("native GPIO: ownership/defaults/256-byte waveform/bounds/failures PASS");
    return 0;
}
