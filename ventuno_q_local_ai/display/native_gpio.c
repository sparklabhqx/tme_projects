/* SPDX-License-Identifier: GPL-2.0-or-later
 * Bounded userspace GPIO-v2 SPI writer. No MMIO, privilege, kernel module,
 * pinmux changes, arbitrary offsets, or GPIO ownership bypass.
 * Python MUST perform the existing board/boot-safety checks before open().
 */
#include <errno.h>
#include <fcntl.h>
#include <linux/gpio.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define ALL_LINES 31u
#define MOSI 1u
#define CLOCK 2u
#define MAX_BYTES 4096u

int lcd_gpio_abi(void) { return 1; }

int lcd_gpio_open(const char *path)
{
    const unsigned int offsets[5] = {26, 27, 28, 106, 107};
    struct gpiochip_info info = {0};
    struct gpio_v2_line_request request = {0};
    int chip = open(path, O_RDONLY | O_CLOEXEC);
    if (chip < 0) return -1;
    if (ioctl(chip, GPIO_GET_CHIPINFO_IOCTL, &info) < 0) goto fail;
    if (strcmp(info.label, "f100000.pinctrl") != 0 || info.lines <= 107) {
        errno = ENODEV;
        goto fail;
    }
    memcpy(request.offsets, offsets, sizeof(offsets));
    memcpy(request.consumer, "ventuno-lcd", sizeof("ventuno-lcd"));
    request.num_lines = 5;
    request.config.flags = GPIO_V2_LINE_FLAG_OUTPUT;
    request.config.num_attrs = 1;
    request.config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES;
    request.config.attrs[0].attr.values = 28; /* MOSI=0 CLK=0 CS=1 DC=1 RESET=1 */
    request.config.attrs[0].mask = ALL_LINES;
    if (ioctl(chip, GPIO_V2_GET_LINE_IOCTL, &request) < 0) goto fail;
    close(chip);
    return request.fd; /* kernel atomically refuses already-owned lines */
fail: {
    int error = errno;
    close(chip);
    errno = error;
    return -1;
}}

int lcd_gpio_set(int fd, unsigned int mask, unsigned int bits)
{
    if (!mask || (mask & ~ALL_LINES) || (bits & ~mask)) {
        errno = EINVAL;
        return -1;
    }
    struct gpio_v2_line_values values = {.bits = bits, .mask = mask};
    return ioctl(fd, GPIO_V2_LINE_SET_VALUES_IOCTL, &values);
}

int lcd_gpio_write(int fd, const unsigned char *data, size_t length)
{
    if ((!data && length) || length > MAX_BYTES) {
        errno = EINVAL;
        return -1;
    }
    int previous = -1; /* first bit always explicitly establishes MOSI */
    for (size_t i = 0; i < length; ++i) {
        for (int bit = 7; bit >= 0; --bit) {
            int value = (data[i] >> bit) & 1;
            /* Only clock and, when necessary, data change. Never rewrite the
             * three stable CS/DC/RESET pins for every SPI edge as GPIO-v1 did. */
            unsigned int mask = CLOCK | (value != previous ? MOSI : 0);
            if (lcd_gpio_set(fd, mask, mask & (unsigned int)value) < 0) return -1;
            if (lcd_gpio_set(fd, CLOCK, CLOCK) < 0) return -1;
            previous = value;
        }
    }
    return 0;
}
