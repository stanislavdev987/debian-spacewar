#!/usr/bin/python3
"""Прогон реальных обработчиков патченного дерева, вместо DSI и SPI эмулируется ввод/вывод."""
import subprocess
import sys
import tempfile
from pathlib import Path


def section(path, first, after):
    src = path.read_text()
    start = src.index(first)
    return src[start:src.index(after, start)]


kernel = Path(sys.argv[1]) / 'drivers'
driver = kernel / 'gpu/drm/panel/panel-visionox-rm692e5.c'
prepare = section(driver, 'static int visionox_rm692e5_prepare(',
                  'static int visionox_rm692e5_unprepare(')
panel = section(driver, 'static int visionox_rm692e5_bl_update_status(',
                'static const struct backlight_ops')
touch = section(kernel / 'input/touchscreen/focaltech_touch/focaltech_core.c',
                'static int fts_read_touchdata(', 'static int fts_irq_read_report(')

source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
typedef uint8_t u8;
typedef uint16_t u16;
struct visionox_rm692e5 {
    int bl_lock, supplies, reset_gpio;
    bool bl_ready;
    struct mipi_dsi_device *dsi;
    int dsc;
};
struct drm_panel { struct visionox_rm692e5 *ctx; };
struct drm_dsc_picture_parameter_set { int unused; };
struct mipi_dsi_multi_context { struct mipi_dsi_device *dsi; int accum_err; };
static int on_error, dsc_error, powered, reset;
#define to_visionox_rm692e5(panel) ((panel)->ctx)
#define regulator_bulk_enable(n, s) (powered = 1, 0)
#define visionox_rm692e5_reset(ctx) (reset = 0)
#define visionox_rm692e5_on(ctx) (on_error)
#define drm_dsc_pps_payload_pack(pps, dsc) ((void)(pps))
#define mipi_dsi_picture_parameter_set_multi(ctx, pps) ((ctx)->accum_err = dsc_error)
#define mipi_dsi_compression_mode_ext_multi(...) ((void)0)
#define mipi_dsi_msleep(...) ((void)0)
#define gpiod_set_value_cansleep(pin, value) (reset = (value))
#define regulator_bulk_disable(n, s) do { assert(powered && reset); powered = 0; } while (0)
struct mipi_dsi_device { unsigned long mode_flags; struct visionox_rm692e5 *ctx; };
struct backlight_device {
    struct mipi_dsi_device *dsi;
    struct { int max_brightness, brightness; } props;
};
#define MIPI_DSI_MODE_LPM 0x800ul
#define MIPI_DCS_GET_DISPLAY_BRIGHTNESS 0x52
#define guard(mutex) (void)
#define bl_get_data(bl) ((bl)->dsi)
#define backlight_get_brightness(bl) ((bl)->props.brightness)
#define mipi_dsi_get_drvdata(dsi) ((dsi)->ctx)
static int calls, read_status, write_status, value;
static int mipi_dsi_dcs_set_display_brightness_large(struct mipi_dsi_device *dsi, u16 v) {
    assert(!(dsi->mode_flags & MIPI_DSI_MODE_LPM));
    ++calls;
    value = v;
    return write_status;
}
static ssize_t mipi_dsi_dcs_read(struct mipi_dsi_device *dsi, int cmd, u8 *buf, size_t len) {
    assert(!(dsi->mode_flags & MIPI_DSI_MODE_LPM));
    assert(cmd == 0x52 && len == 2);
    ++calls;
    memset(buf, 0xff, len);
    if (read_status >= 1) buf[0] = (u8)(value >> 8);
    if (read_status >= 2) buf[1] = (u8)value;
    return read_status;
}
#define FTS_TOUCH_DATA_LEN (10 * 6 + 2)
#define FTS_TOUCH_E_NUM 1
#define FTS_MAX_TOUCH_BUF 4096
#define TOUCH_FW_INIT 0x81
#define TOUCH_IGNORE 0xfe
#define TOUCH_ERROR 0xff
#define READ_ONCE(v) (v)
#define max_t(t,a,b) ((t)(a) > (t)(b) ? (t)(a) : (t)(b))
#define dev_err(...) ((void)0)
#define dev_info(...) ((void)0)
struct fts_ts_data {
    u16 touch_size, ta_size;
    u8 touch_addr;
    int log_level;
    bool fw_is_running;
};
static int spi_calls, spi_case, recoveries, releases;
static struct fts_ts_data ts;
static void fts_release_all_finger(void) { ++releases; }
static void fts_fw_recovery(void) { ++recoveries; }
static void fts_show_touch_buffer(u8 *buf, u16 size) {
    assert(buf != NULL && size == ts.ta_size);
}
static int fts_read(u8 *addr, int len, u8 *buf, u16 size) {
    ++spi_calls;
    assert(*addr == 1 && len == 1 && size == ts.ta_size);
    ts.touch_size = 64123; /* emulate a concurrent diagnostic size change */
    if (spi_case == 1) return -EIO;
    if (spi_case == 2) return 0;
    memset(buf, spi_case == 3 ? 0xef : 0x2a, size);
    return 0;
}
''' + prepare + panel + touch + r'''
int main(void) {
    struct visionox_rm692e5 ctx = {0};
    struct mipi_dsi_device dsi = {.ctx = &ctx};
    struct drm_panel panel = {.ctx = &ctx};
    ctx.dsi = &dsi;
    on_error = -EIO;
    assert(visionox_rm692e5_prepare(&panel) == -EIO && !powered && !ctx.bl_ready);
    on_error = 0;
    dsc_error = -ETIMEDOUT;
    assert(visionox_rm692e5_prepare(&panel) == -ETIMEDOUT && !powered && !ctx.bl_ready);
    dsc_error = 0;
    assert(!visionox_rm692e5_prepare(&panel) && powered && !reset && ctx.bl_ready);
    struct backlight_device bl = {.dsi = &dsi, .props = {4095, 2047}};
    for (int lpm=0; lpm < 2; ++lpm) {
        const unsigned long flags = 0x63ul | (lpm ? MIPI_DSI_MODE_LPM : 0);
        dsi.mode_flags = flags;
        ctx.bl_ready = false;
        calls = 0;
        assert(visionox_rm692e5_bl_update_status(&bl) == 0);
        assert(visionox_rm692e5_bl_get_brightness(&bl) == 0);
        assert(calls == 0 && dsi.mode_flags == flags);
        ctx.bl_ready = true;
        read_status = 2;
        write_status = 0;
        for (int n=0; n<=4095; ++n) {
            bl.props.brightness = n;
            assert(visionox_rm692e5_bl_update_status(&bl) == 0);
            assert(value == n && dsi.mode_flags == flags);
            assert(visionox_rm692e5_bl_get_brightness(&bl) == n);
            assert(dsi.mode_flags == flags);
        }
        assert(calls == 8192);
        value = 4096;
        assert(visionox_rm692e5_bl_get_brightness(&bl) == -ERANGE);
        for (read_status=0; read_status < 2; ++read_status) {
            assert(visionox_rm692e5_bl_get_brightness(&bl) == -ENODATA);
            assert(dsi.mode_flags == flags);
        }
        read_status = -EIO;
        write_status = -ETIMEDOUT;
        assert(visionox_rm692e5_bl_get_brightness(&bl) == -EIO);
        assert(dsi.mode_flags == flags);
        assert(visionox_rm692e5_bl_update_status(&bl) == -ETIMEDOUT);
        assert(dsi.mode_flags == flags);
    }
    puts("PANEL_DSI_MOCK_OK: 4096 levels x 2 flag states + blank, short, range, failures");
    u8 bytes[4098];
    ts.log_level = 3;
    for (unsigned n=0; n<=UINT16_MAX; ++n) {
        memset(bytes, 0x5c, sizeof(bytes));
        ts.touch_size = n;
        spi_calls = 0;
        int ret = fts_read_parse_touchdata(&ts, &bytes[1]);
        if (n<3 || n>4096) {
            assert(ret == TOUCH_ERROR && spi_calls == 0);
            assert(bytes[1] == 0x5c);
        } else {
            assert(ret == 2 && spi_calls == 1 && ts.ta_size == n);
            assert(bytes[n] == 0x2a);
            unsigned last = n < 64 ? 64 : n;
            for (unsigned i=n+1; i<=last; ++i) assert(bytes[i] == 0xff);
            assert(bytes[last+1] == 0x5c);
        }
        assert(bytes[0] == 0x5c && bytes[4097] == 0x5c);
    }
    int expected[] = {2, TOUCH_ERROR, TOUCH_FW_INIT, TOUCH_IGNORE};
    for (spi_case = 0; spi_case < 4; ++spi_case) {
        ts.touch_size = 62;
        assert(fts_read_parse_touchdata(&ts, bytes) == expected[spi_case]);
    }
    assert(recoveries == 1 && releases == 1 && ts.fw_is_running);
    puts("FTS_SPI_MOCK_OK: 65536 lengths + canaries, padding, I/O error, FW init and recovery");
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'test')
    subprocess.run(['cc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-x', 'c', '-', '-o', exe], input=source, text=True, check=True)
    subprocess.run([exe], check=True)
