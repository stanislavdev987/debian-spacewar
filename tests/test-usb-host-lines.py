#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Драйвер USB2 PHY из патченного дерева целиком, вместо ядра и регистров заглушки.

Запуск: python3 tests/test-usb-host-lines.py LINUX
Телефон не нужен. Электрическую часть и настоящую гонку с ролью не проверяет.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

driver = (Path(sys.argv[1]) / 'drivers/phy/qualcomm/phy-qcom-snps-femto-v2.c').read_text()
driver = '\n'.join(line for line in driver.splitlines() if not line.startswith('#include'))

stubs = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef int32_t s32;
#define BIT(n) (1u << (n))
#define GENMASK(h, l) (((~0u) << (l)) & (~0u >> (31 - (h))))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define __ffs(x) __builtin_ctz(x)
#define container_of(p, type, member) ((type *)((char *)(p) - offsetof(type, member)))
#define __iomem
#define __maybe_unused __attribute__((unused))
#define GFP_KERNEL 0
#define THIS_MODULE NULL

struct device_node { int unused; };
struct device { struct device_node *of_node; void *data; };
struct platform_device { struct device dev; };
struct resource { unsigned long long start; };
struct clk { int unused; };
struct clk_bulk_data { const char *id; struct clk *clk; };
struct reset_control { int unused; };
struct regulator_bulk_data { const char *supply; };
struct mutex { int held; };
struct work_struct { void (*func)(struct work_struct *); };
struct delayed_work { struct work_struct work; bool pending; unsigned long delay; };
struct workqueue_struct { int unused; };
enum phy_mode { PHY_MODE_INVALID, PHY_MODE_USB_HOST, PHY_MODE_USB_DEVICE = 5 };
struct phy;
struct phy_ops {
    int (*init)(struct phy *);
    int (*exit)(struct phy *);
    int (*set_mode)(struct phy *, enum phy_mode, int);
    void *owner;
};
struct phy { struct device dev; void *data; const struct phy_ops *ops; };
struct phy_provider { int unused; };
struct of_device_id { const char *compatible; const void *data; };
struct dev_pm_ops { int (*suspend)(struct device *); int (*resume)(struct device *); };
#define SET_RUNTIME_PM_OPS(s, r, i) .suspend = s, .resume = r,
struct platform_driver {
    int (*probe)(struct platform_device *);
    struct { const char *name; const struct dev_pm_ops *pm;
             const struct of_device_id *of_match_table; } driver;
};
#define module_platform_driver(d)
#define MODULE_DEVICE_TABLE(a, b)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)

/* registers: any access while the PHY has no clocks or is in reset is a bug */
static u8 regs[0x400];
static int clocks_on;
static u32 writes[64];
static int nwrites;
static u32 readl_relaxed(const void *a) { u32 v; assert(clocks_on); memcpy(&v, a, 4); return v; }
static void writel_relaxed(u32 v, void *a) {
    assert(clocks_on);
    if (nwrites < 64) writes[nwrites++] = (u32)((u8 *)a - regs);
    memcpy(a, &v, 4);
}

static struct resource res;
static bool is_spacewar;
static int logged;
#define dev_info(...) ((void)++logged)
#define dev_err(...) ((void)0)
#define dev_dbg(...) ((void)0)
#define dev_vdbg(...) ((void)0)
#define dev_err_probe(d, err, ...) (err)
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define usleep_range(a, b) ((void)0)
static void *devm_kzalloc(struct device *d, size_t n, int f) {
    static long long pool[512]; (void)d; (void)f;
    assert(n <= sizeof(pool)); memset(pool, 0, sizeof(pool)); return pool;
}
static void *devm_kcalloc(struct device *d, size_t n, size_t size, int f) {
    static struct clk_bulk_data c[4]; (void)d; (void)f;
    assert(n <= 4 && size == sizeof(c[0])); memset(c, 0, sizeof(c)); return c;
}
static struct clk *devm_clk_get(struct device *d, const char *id) { static struct clk c; (void)d; (void)id; return &c; }
#define devm_clk_get_optional devm_clk_get
static struct reset_control *devm_reset_control_get_exclusive(struct device *d, const char *id) {
    static struct reset_control r; (void)d; (void)id; return &r;
}
static int reset_control_assert(struct reset_control *r) { (void)r; memset(regs, 0, sizeof(regs)); return 0; }
static int reset_control_deassert(struct reset_control *r) { (void)r; return 0; }
static int clk_bulk_prepare_enable(int n, struct clk_bulk_data *c) { (void)n; (void)c; clocks_on = 1; return 0; }
static void clk_bulk_disable_unprepare(int n, struct clk_bulk_data *c) { (void)n; (void)c; clocks_on = 0; }
static int regulator_bulk_enable(int n, struct regulator_bulk_data *v) { (void)n; (void)v; return 0; }
static int regulator_bulk_disable(int n, struct regulator_bulk_data *v) { (void)n; (void)v; return 0; }
static int devm_regulator_bulk_get(struct device *d, int n, struct regulator_bulk_data *v) {
    (void)d; (void)n; (void)v; return 0;
}
static void *devm_platform_ioremap_resource(struct platform_device *p, int i) { (void)p; (void)i; return regs; }
static void *devm_platform_get_and_ioremap_resource(struct platform_device *p, int i, struct resource **r) {
    (void)p; (void)i; *r = &res; return regs;
}
static bool of_machine_is_compatible(const char *s) { return is_spacewar && !strcmp(s, "nothing,spacewar"); }
static const void *of_device_get_match_data(struct device *d) { (void)d; return NULL; }
static int of_property_read_s32(struct device_node *n, const char *p, s32 *v) { (void)n; (void)p; (void)v; return -EINVAL; }
static void pm_runtime_get_noresume(struct device *d) { (void)d; }
static void pm_runtime_set_active(struct device *d) { (void)d; }
static int devm_pm_runtime_enable(struct device *d) { (void)d; return 0; }
static void pm_runtime_put_noidle(struct device *d) { (void)d; }
static void pm_runtime_forbid(struct device *d) { (void)d; }
static void pm_runtime_put(struct device *d) { (void)d; }
static struct phy the_phy;
static struct phy *devm_phy_create(struct device *d, struct device_node *n, const struct phy_ops *ops) {
    (void)d; (void)n; the_phy.ops = ops; return &the_phy;
}
static void dev_set_drvdata(struct device *d, void *p) { d->data = p; }
static void *dev_get_drvdata(struct device *d) { return d->data; }
static void phy_set_drvdata(struct phy *p, void *d) { p->data = d; }
static void *phy_get_drvdata(struct phy *p) { return p->data; }
static struct phy *of_phy_simple_xlate;
static struct phy_provider *devm_of_phy_provider_register(struct device *d, struct phy *x) {
    static struct phy_provider p; (void)d; (void)x; return &p;
}

/* one delayed work is all the driver has */
static struct delayed_work *queued;
static struct mutex *any_lock;
static struct workqueue_struct freezable, *system_freezable_wq = &freezable;
static void mutex_init(struct mutex *m) { m->held = 0; any_lock = m; }
static void mutex_lock(struct mutex *m) { assert(!m->held); m->held = 1; }
static void mutex_unlock(struct mutex *m) { assert(m->held); m->held = 0; }
#define msecs_to_jiffies(ms) ((unsigned long)(ms))
static struct delayed_work *to_delayed_work(struct work_struct *w) { return container_of(w, struct delayed_work, work); }
static bool queue_delayed_work(struct workqueue_struct *q, struct delayed_work *w, unsigned long delay) {
    assert(q == system_freezable_wq && !w->pending);
    w->pending = true; w->delay = delay; queued = w; return true;
}
static bool cancel_delayed_work_sync(struct delayed_work *w) {
    bool was = w->pending;
    assert(!any_lock || !any_lock->held); /* the work takes it: deadlock otherwise */
    w->pending = false; return was;
}
static int devm_delayed_work_autocancel(struct device *d, struct delayed_work *w,
                                        void (*fn)(struct work_struct *)) {
    (void)d; w->work.func = fn; w->pending = false; return 0;
}
'''

main = r'''
static struct platform_device pdev;
static bool pending(void) { return queued && queued->pending; }
static unsigned long fire(void) {
    unsigned long delay = queued->delay;
    assert(pending());
    queued->pending = false;
    queued->work.func(&queued->work);
    return delay;
}
static void stick(void) { regs[0x3c] = 0x09; regs[0x64] = 0x0e; regs[0x94] = 0x01; }
static bool stuck(void) { return regs[0x3c] == 0x09 && regs[0x64] == 0x0e && regs[0x94] == 0x01; }
static bool released(void) { return regs[0x3c] == 0x01 && regs[0x64] == 0x06 && regs[0x94] == 0x00; }
static void mode(enum phy_mode m) { nwrites = 0; assert(!the_phy.ops->set_mode(&the_phy, m, 0)); }
static void probe(bool board, unsigned long long addr) {
    is_spacewar = board; res.start = addr; queued = NULL; clocks_on = 0;
    memset(regs, 0, sizeof(regs));
    assert(!qcom_snps_hsphy_probe(&pdev));
}

int main(void) {
    probe(true, 0x088e3000);
    /* PHY off: the mode is remembered, nothing is touched or queued */
    mode(PHY_MODE_USB_HOST);
    assert(!nwrites && !pending());
    /* init while already in host mode arms the checks */
    assert(!the_phy.ops->init(&the_phy) && pending() && queued->delay == 500);

    /* switch to host: released at once, in the order OPMODE, datapath, SUSPEND_N_SEL */
    mode(PHY_MODE_USB_DEVICE);
    assert(!pending() && !nwrites);
    stick();
    logged = 0;
    mode(PHY_MODE_USB_HOST);
    assert(released());
    assert(nwrites == 3 && writes[0] == 0x3c && writes[1] == 0x94 && writes[2] == 0x64);
    assert(logged == 1);

    /* the state comes back: four more looks at 0.5, 1, 2 and 5 s, then silence */
    unsigned long at = 0, expected[] = {500, 1000, 2000, 5000};
    for (int i = 0; i < 4; ++i) {
        stick();
        at += fire();
        assert(at == expected[i] && released());
    }
    assert(!pending() && logged == 5);
    /* a look that finds nothing writes nothing */
    mode(PHY_MODE_USB_HOST);
    nwrites = 0;
    fire();
    assert(!nwrites && released());

    /* leaving host cancels, and device mode keeps its registers */
    mode(PHY_MODE_USB_HOST);
    stick();
    mode(PHY_MODE_USB_DEVICE);
    assert(!pending() && !nwrites && stuck());

    /* exit cancels before the PHY is powered off */
    mode(PHY_MODE_USB_HOST);
    assert(pending() && !the_phy.ops->exit(&the_phy) && !pending());
    mode(PHY_MODE_USB_HOST);
    assert(!nwrites && !pending());

    /* another board, and the other PHY of this board: never touched */
    struct { bool board; unsigned long long addr; } other[] = {{false, 0x088e3000}, {true, 0x088e4000}};
    for (int i = 0; i < 2; ++i) {
        probe(other[i].board, other[i].addr);
        assert(!the_phy.ops->init(&the_phy));
        stick();
        mode(PHY_MODE_USB_HOST);
        assert(stuck() && !nwrites && !pending());
    }
    puts("USB_HOST_LINES_OK: release order, 0.5/1/2/5 s, cancel, device untouched, other PHY untouched");
    return 0;
}
'''

with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'test')
    subprocess.run(['cc', '-std=gnu11', '-O2', '-Wall', '-Werror=implicit-function-declaration',
                    '-Werror=incompatible-pointer-types', '-Wno-unused', '-x', 'c', '-', '-o', exe],
                   input=stubs + driver + main, text=True, check=True)
    subprocess.run([exe], check=True)
