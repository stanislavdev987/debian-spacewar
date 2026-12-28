#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Обработчик HFI IRQ и подъём GMU из патченного дерева, вместо регистров заглушки.

Запуск: python3 tests/test-gpu-gmu-irq.py LINUX
Телефон не нужен. Настоящую гонку и железо не проверяет.
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

source = (Path(sys.argv[1]) / 'drivers/gpu/drm/msm/adreno/a6xx_gmu.c').read_text()


def function(signature):
    found = re.findall(r'^' + re.escape(signature) + r'\(.*?^}\n', source, re.M | re.S)
    if len(found) != 1:
        raise SystemExit(signature + ': функций ' + str(len(found)))
    return found[0]


mask = re.findall(r'^#define A6XX_HFI_IRQ_MASK.*?[^\\]\n', source, re.M | re.S)
if len(mask) != 1:
    raise SystemExit('A6XX_HFI_IRQ_MASK не найден')

stubs = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
typedef uint32_t u32;
typedef int irqreturn_t;
#define IRQ_HANDLED 1
#define WARN(cond, ...) (cond)

enum { REG_A6XX_GMU_GMU2HOST_INTR_INFO, REG_A6XX_GMU_GMU2HOST_INTR_CLR,
       REG_A6XX_GMU_GMU2HOST_INTR_MASK, REG_A6XX_GMU_AO_HOST_INTERRUPT_CLR,
       REG_A6XX_GMU_AO_HOST_INTERRUPT_MASK, REG_A6XX_GMU_GENERAL_7,
       REG_A7XX_CX_MISC_TCM_RET_CNTL };
#define A6XX_GMU_GMU2HOST_INTR_INFO_MSGQ (1u << 0)
#define A6XX_GMU_GMU2HOST_INTR_INFO_CM3_FAULT (1u << 23)
#define A6XX_GMU_IRQ_MASK 0u
enum { GMU_WARM_BOOT, GMU_COLD_BOOT };

#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define IS_ERR_OR_NULL(ptr) (!(ptr))
enum { ADRENO_6XX, ADRENO_8XX_GEN1 };
struct device { int refs; };
struct msm_gpu { int unused; };
struct adreno_info { int family; };
struct adreno_gpu { struct msm_gpu base; struct adreno_info *info; };
struct a6xx_gmu {
    struct device *dev, *gxpd;
    bool initialized, hung, legacy;
    void *core_clk, *hub_clk, *clocks;
    int nr_clocks, gmu_irq, hfi_irq;
};
struct a6xx_gpu { struct adreno_gpu base; struct a6xx_gmu gmu; };

/* GMU2HOST: CLR clears bits of INFO, a mask bit set to 1 keeps that bit off the line */
static u32 info, intr_mask;
static int faults, boots;
static bool hfi_enabled;
static bool line(void) { return info & ~intr_mask; }
static u32 gmu_read(struct a6xx_gmu *g, int reg) {
    (void)g; return reg == REG_A6XX_GMU_GMU2HOST_INTR_INFO ? info : 0;
}
static void gmu_write(struct a6xx_gmu *g, int reg, u32 value) {
    (void)g;
    if (reg == REG_A6XX_GMU_GMU2HOST_INTR_CLR) info &= ~value;
    if (reg == REG_A6XX_GMU_GMU2HOST_INTR_MASK) intr_mask = value;
}
static void a6xx_gmu_fault(struct a6xx_gmu *g) { (void)g; ++faults; }
#define dev_err_ratelimited(dev, ...) ((void)(dev))

static int adreno_is_a740_family(struct adreno_gpu *g) { (void)g; return 0; }
static int adreno_is_a7xx(struct adreno_gpu *g) { (void)g; return 0; }
static int adreno_is_a8xx(struct adreno_gpu *g) { (void)g; return 0; }
static u32 a6xx_cx_misc_read(struct a6xx_gpu *g, int reg) { (void)g; (void)reg; return 0; }
static int fail_step, step;
static int acquire(void) { return ++step == fail_step ? -EIO : 0; }
static int pm_runtime_resume_and_get(struct device *d) {
    int ret = acquire();
    if (!ret) ++d->refs;
    return ret;
}
static int pm_runtime_get_sync(struct device *d) { ++d->refs; return acquire(); }
static void pm_runtime_put(struct device *d) { assert(d->refs == 1); --d->refs; }
static void a6xx_gmu_gxpd_put(struct a6xx_gmu *g) { pm_runtime_put(g->gxpd); }
static int clk_set_rate(void *clk, unsigned long rate) { return acquire(); }
static int clk_bulk_prepare_enable(int n, void *c) { return acquire(); }
static void clk_bulk_disable_unprepare(int n, void *c) { (void)n; (void)c; }
static int a6xx_gmu_secure_init(struct a6xx_gpu *g) { (void)g; return 0; }
static void a8xx_gpu_get_slice_info(struct msm_gpu *g) { (void)g; }
static void a6xx_gmu_set_initial_bw(struct msm_gpu *g, struct a6xx_gmu *m) { (void)g; (void)m; }
static void a6xx_rpmh_stop(struct a6xx_gmu *g) { (void)g; }
static void enable_irq(int irq) { if (irq == 2) hfi_enabled = true; }
static void disable_irq(int irq) { if (irq == 2) hfi_enabled = false; }
static int a6xx_gmu_fw_start(struct a6xx_gmu *g, int status) {
    (void)g; assert(status == GMU_COLD_BOOT); ++boots; return 0;
}
/* the GMU answers on the queue while the host still has the HFI interrupt off */
static bool line_at_start;
static int a6xx_hfi_start(struct a6xx_gmu *g, int status) {
    (void)g; (void)status;
    info |= A6XX_GMU_GMU2HOST_INTR_INFO_MSGQ;
    line_at_start = line();
    info &= ~A6XX_GMU_GMU2HOST_INTR_INFO_MSGQ;
    return 0;
}
static void a6xx_gmu_set_initial_freq(struct msm_gpu *g, struct a6xx_gmu *m) { (void)g; (void)m; }
'''

main = r'''
int main(void) {
    static struct a6xx_gpu gpu;
    static struct adreno_info adreno = { .family = ADRENO_6XX };
    static struct device cx, gx;
    struct a6xx_gmu *gmu = &gpu.gmu;
    gpu.base.info = &adreno;
    gmu->dev = &cx;
    gmu->gxpd = &gx;
    gmu->initialized = true;
    gmu->gmu_irq = 1;
    gmu->hfi_irq = 2;
    const u32 cm3 = A6XX_GMU_GMU2HOST_INTR_INFO_CM3_FAULT;

    /* MSGQ and every OOB ack are polled for: the handler must leave them alone */
    info = ~cm3;
    a6xx_hfi_irq(2, gmu);
    if (info != ~cm3) { puts("FAIL: the handler cleared bits that are polled for"); return 1; }
    assert(!faults);
    /* a firmware fault is still acknowledged and reported, the rest stays */
    info = ~0u;
    a6xx_hfi_irq(2, gmu);
    assert(info == ~cm3 && faults == 1);

    /* resume after power off: the mask register reads 0 */
    info = 0;
    intr_mask = 0;
    /* Failed CX, GX, core/hub rates or bulk enable must stop before MMIO. */
    for (fail_step = 1; fail_step <= 5; ++fail_step) {
        step = 0;
        assert(a6xx_gmu_resume(&gpu) == -EIO);
        assert(step == fail_step && !cx.refs && !gx.refs);
        assert(!boots && !hfi_enabled && !intr_mask);
    }
    fail_step = step = 0;
    assert(!a6xx_gmu_resume(&gpu) && boots == 1);
    assert(cx.refs == 1 && gx.refs == 1);
    if (line_at_start) { puts("FAIL: an HFI reply raises the interrupt line during boot"); return 1; }
    /* afterwards only the fault is unmasked and the interrupt is on */
    assert(intr_mask == ~cm3 && hfi_enabled);
    puts("GPU_GMU_IRQ_OK: polled bits kept, CM3 fault handled, HFI masked during boot");
    return 0;
}
'''

code = (stubs + mask[0] + function('static irqreturn_t a6xx_hfi_irq')
        + function('static int a6xx_gmu_gxpd_get')
        + function('int a6xx_gmu_resume') + main)

with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'test')
    subprocess.run(['cc', '-std=gnu11', '-O2', '-Wall', '-Werror=implicit-function-declaration',
                    '-Werror=incompatible-pointer-types', '-Wno-unused', '-x', 'c', '-', '-o', exe],
                   input=code, text=True, check=True)
    subprocess.run([exe], check=True)
