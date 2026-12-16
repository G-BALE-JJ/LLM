/* Isolated RV64 CPU replay of *recorded* window decisions. No device access.
 * Allocator service and NoC delay are intentionally absent from this kernel. */
#include <stdint.h>
#include <stdio.h>
#include "observations.h"

struct worker {
    uint64_t handle[72];
    uint64_t protected_consumer, last_reclaimed;
    uint32_t current, last_attempt;
};

static volatile struct worker state[4];
static volatile const struct observation *input = observations;

static inline uint64_t ticks(void) {
    uint64_t v;
    __asm__ volatile ("fence rw,rw\nrdcycle %0\nfence rw,rw" : "=r"(v) :: "memory");
    return v;
}

__attribute__((noinline))
static unsigned replay(unsigned count) {
    unsigned accepted = 0;
    for (unsigned rep = 0; rep < count; ++rep) {
        for (unsigned j = 0; j < NOBS; ++j) {
            const volatile struct observation *v = &input[j];
            volatile struct worker *w = &state[v->worker & 3];
            /* The trace supplies one eligible candidate per (worker,layer).
             * Include reading the snapshot and initializing its local state. */
            w->protected_consumer = v->protected_consumer;
            w->last_attempt = 0;
            w->current = 0;
            unsigned window = ((v->destination - v->base) % v->stride) / 128 / 32;
            if (window != w->current + 1 || window != 1 || v->dispatched ||
                w->protected_consumer != v->consumer || w->last_attempt == window)
                continue;
            w->last_attempt = window;
            w->last_reclaimed = v->reclaimed;
            if (v->pages < 80 || v->entries < 17) continue;
            /* A recorded result in memory is not an implemented request port. */
            if (v->handle) {
                w->handle[v->slot] = v->handle;
                ++accepted;
            }
        }
    }
    return accepted;
}

int main(void) {
    unsigned warmup = replay(1);
    uint64_t start = ticks();
    unsigned n = replay(REPS);
    uint64_t end = ticks();
    printf("RESULT decisions=%u granted=%u cycles=%llu warmup=%u\n",
           NOBS * REPS, n, (unsigned long long)(end-start), warmup);
    return (warmup == EXPECTED && n == EXPECTED * REPS) ? 0 : 1;
}
