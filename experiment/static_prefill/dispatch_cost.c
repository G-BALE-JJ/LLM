/* Replay complete dispatch descriptors and completion tags in guest RAM.
 * Events arrive in observed order. No modeled device port, ready scan,
 * cross-manager arbitration or allocator transactions are implied. */
#include <stdint.h>
#include <stdio.h>

struct event {
    uint32_t index;
    uint32_t lane;
};
struct task { uint64_t words[40]; };
struct workload {
    struct event events[2*COUNT];
    struct task tasks[COUNT];
};
extern const struct workload work;
__asm__(".section .rodata\n.balign 64\n.global work\nwork:\n.incbin \"events.bin\"\n.previous");

/* Four workers, each with one primary and one SFU task in flight.
 * This is ordinary target memory, not an additional device queue. */
static volatile struct task sent[8];
static volatile uint32_t occupied[8];

static inline uint64_t ticks(void) {
    uint64_t v;
    __asm__ volatile ("fence rw,rw\nrdcycle %0\nfence rw,rw" : "=r"(v) :: "memory");
    return v;
}

static unsigned run(void) {
    unsigned retired = 0;
    for (unsigned n = 0; n < 2*COUNT; ++n) {
        const struct event e = work.events[n];
        const unsigned lane = e.lane & 7u;
        const unsigned id = e.index + 1;
        if (e.lane & 8u) {
            if (occupied[lane] != id) return 0;
            occupied[lane] = 0;
            ++retired;
        } else {
            if (occupied[lane] || e.index >= COUNT) return 0;
            const struct task *t = &work.tasks[e.index];
            if ((t->words[1] & 3u) != lane/2) return 0;
#ifdef STAGE
#ifdef ALL_WORDS
#pragma GCC unroll 40
#endif
            for (unsigned k = 0; k < 40; ++k)
                sent[lane].words[k] = t->words[k];
#endif
            occupied[lane] = id;
        }
    }
    return retired;
}

int main(void) {
    uint64_t begin = ticks();
    unsigned done = run();
    uint64_t end = ticks();
    printf("DISPATCH tasks=%u cycles=%llu\n", done, (unsigned long long)(end-begin));
    return done == COUNT ? 0 : 1;
}
