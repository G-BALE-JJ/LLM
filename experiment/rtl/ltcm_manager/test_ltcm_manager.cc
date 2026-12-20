#include "Vltcm_manager.h"
#include "verilated.h"
#ifdef TEST_VCD
#include "verilated_vcd_c.h"
#endif

#include <algorithm>
#include <cassert>
#ifndef TEST_SINGLE_PAGE_COMMIT
#define TEST_SINGLE_PAGE_COMMIT 0
#endif
#ifndef TEST_STREAM
#define TEST_STREAM 0
#endif
#ifndef TEST_SPLIT
#define TEST_SPLIT 0
#endif
#ifndef TEST_INTERVAL
#define TEST_INTERVAL 1
#endif
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#ifndef TEST_SEGMENTS
#define TEST_SEGMENTS 4
#endif
#ifndef TEST_SLOTS
#define TEST_SLOTS 64
#endif
#ifndef TEST_PAGE_BYTES
#define TEST_PAGE_BYTES 4096
#endif

namespace {
constexpr unsigned page = TEST_PAGE_BYTES;
constexpr unsigned capacity = 2 * 1024 * 1024;
constexpr unsigned frames = capacity / page;
constexpr unsigned landingBytes = 4096;
constexpr unsigned landingPages = landingBytes / page;
constexpr unsigned entries = TEST_SLOTS;
constexpr unsigned slotMask = entries == 64 ? 63 : 127;
constexpr unsigned output = 6, dma = 5, weight = 1;
constexpr unsigned granted = 0, directory = 2, pages = 3, fragmented = 4;

struct Request {
    unsigned bytes;
    unsigned use = output;
    unsigned segments = 8;
    uint64_t extend = 0;
    bool borrow = false;
};

struct Reservation {
    uint64_t start, ready;
    unsigned status;
    std::vector<uint64_t> handles;
};

struct Span {
    unsigned address;
    unsigned bytes;
};

struct Translation {
    unsigned latency;
    std::vector<Span> spans;
};

class Bench {
public:
    explicit Bench(const char* path, const char* waveform = nullptr) : trace(path)
    {
        assert(trace.good());
#ifdef TEST_VCD
        if (waveform) {
            dut.trace(&vcd, 99);
            vcd.open(waveform);
        }
#endif
        dut.rst_n = 0;
        dut.reserve_valid = 0;
        dut.descriptor_valid = 0;
        dut.pin_valid = 0;
        dut.close_valid = 0;
        dut.unpin_valid = 0;
        dut.grant_ready = 1;
        dut.translation_ready = 1;
        tick();
        dut.rst_n = 1;
        if (TEST_SPLIT) cycle = 0;
    }

    Reservation reserve(const std::vector<Request>& requests, unsigned expected = granted,
                        const std::vector<Request>& progress = {}, unsigned mode = 0,
                        unsigned sparePages = 0, unsigned spareEntries = 0, uint64_t concurrentPin = 0)
    {
        const auto newCount = std::count_if(requests.begin(), requests.end(), [](const Request& request) {
            return request.extend == 0;
        });
        dut.reserve_count = requests.size();
        dut.reserve_new_count = newCount;
        dut.reserve_first_dma = requests.front().use == dma;
        dut.progress_count = progress.size();
        dut.reserve_mode = mode;
        dut.page_headroom = sparePages * landingPages;
        dut.directory_headroom = spareEntries;
        if (TEST_SPLIT && concurrentPin)
            while (!dut.unpin_ready || !dut.reserve_ready) tick();
        dut.reserve_valid = 1;
        dut.eval();
        while (!dut.reserve_ready) tick();
        if (concurrentPin) {
            dut.pin_handle = concurrentPin;
            dut.pin_bytes = 1;
            dut.pin_valid = 1;
            dut.translation_ready = 0;
            dut.eval();
            assert(dut.pin_ready);
        }
        tick();
        const auto start = cycle - (TEST_INTERVAL - 1);
        dut.reserve_valid = 0;
        dut.pin_valid = 0;
        for (const auto& list : {&requests, &progress}) {
            for (const auto& request : *list) {
                while (!dut.descriptor_ready && !dut.grant_valid) tick();
                if (dut.grant_valid) break;
                dut.descriptor_valid = 1;
                dut.descriptor_bytes = request.bytes;
                dut.descriptor_use = request.use;
                dut.descriptor_segments = request.segments;
                dut.descriptor_extend = request.extend;
                dut.descriptor_borrow = request.borrow;
                tick();
                if (concurrentPin && cycle == start + (TEST_SPLIT ? 5 : 2 * TEST_INTERVAL - 1)) assert(dut.translation_valid);
                dut.descriptor_valid = 0;
            }
        }
        while (!dut.grant_valid) tick();
        if (concurrentPin) {
            assert(dut.translation_valid && !dut.translation_error && dut.translation_count == 1);
            const auto address = slice(dut.translation_addresses, 0, 21);
            assert(slice(dut.translation_bytes, 0, 22) == 1);
            trace << start << " pin " << concurrentPin << " 1 1 " << start + (TEST_SPLIT ? 5 : 2 * TEST_INTERVAL - 1) << " 1 " << address << " 1\n";
            assert(!dut.pin_ready);
            dut.translation_ready = 1;
        }
        assert(dut.grant_status == expected);
        Reservation result{start, cycle, dut.grant_status, {}};
        if (dut.grant_status == granted) {
            for (size_t i = 0; i < requests.size(); ++i) {
                const auto handle = uint64_t(dut.grant_handles[2 * i + 1]) << 32 | dut.grant_handles[2 * i];
                result.handles.push_back(handle);
            }
        } else {
            for (size_t i = 0; i < requests.size(); ++i)
                assert(dut.grant_handles[2 * i] == 0 && dut.grant_handles[2 * i + 1] == 0);
        }
        trace << start << " reserve " << expected << ' ' << cycle << ' ' << mode << ' '
              << sparePages << ' ' << spareEntries << ' ' << requests.size() << ' ' << progress.size();
        for (const auto& list : {&requests, &progress}) {
            for (const auto& request : *list)
                trace << ' ' << request.bytes << ' ' << (request.use + (request.borrow ? 8 : 0))
                      << ' ' << request.segments << ' ' << request.extend;
        }
        for (auto handle : result.handles) trace << ' ' << handle;
        trace << '\n';
        return result;
    }

    Translation translate(uint64_t handle, unsigned bytes, bool valid = true)
    {
        dut.pin_valid = 1;
        dut.pin_handle = handle;
        dut.pin_bytes = bytes;
        dut.eval();
        while (!dut.pin_ready) tick();
        tick();
        const auto start = cycle - (TEST_INTERVAL - 1);
        dut.pin_valid = 0;
        while (!dut.translation_valid) tick();
        assert(bool(dut.translation_error) == !valid);
        Translation result{unsigned(cycle - start), {}};
        for (unsigned i = 0; i < dut.translation_count; ++i) {
            result.spans.push_back({slice(dut.translation_addresses, i * 21, 21),
                                    slice(dut.translation_bytes, i * 22, 22)});
        }
        trace << start << " pin " << handle << ' ' << bytes << ' ' << valid << ' '
              << cycle << ' ' << result.spans.size();
        for (const auto& span : result.spans) trace << ' ' << span.address << ' ' << span.bytes;
        trace << '\n';
        return result;
    }

#if TEST_STREAM
    uint64_t burst(uint64_t handle)
    {
        uint64_t first = 0;
        for (unsigned n = 0; n < 69; ++n) {
            dut.pin_handle = handle + n;
            dut.pin_bytes = 1;
            dut.pin_valid = n < 64;
            dut.eval();
            assert(bool(dut.pin_ready) == (n < 64));
            tick();
            if (n < 64)
                trace << cycle << " pin " << handle+n << " 1 1 " << cycle+5 << " 1 " << n << " 1\n";
            if (n == 5) first = cycle;
            if (n >= 5) {
                assert(dut.translation_valid && !dut.translation_error && dut.translation_count == 1);
                assert(firstAddress() == n-5 && slice(dut.translation_bytes,0,22) == 1);
            }
        }
        const auto ii = (cycle - first) / 63;
        assert(ii == 1);
        for (unsigned n = 0; n < 62; ++n) {
            dut.unpin_valid = 1;
            dut.unpin_handle = handle;
            tick();
            trace << cycle << " unpin " << handle << '\n';
            assert(!dut.unpin_error);
        }
        dut.unpin_valid = 0;
        return ii;
    }
#endif
    void close(uint64_t handle)
    {
        while (!dut.close_ready) tick();
        dut.close_valid = 1;
        dut.close_handle = handle;
        tick();
        if (TEST_SPLIT) {
            dut.close_valid = 0;
            for (int i=0; i<5; ++i) tick();
        }
        assert(!dut.close_error);
        trace << cycle - (TEST_SPLIT ? 5 : TEST_INTERVAL - 1) << " close " << handle << '\n';
        dut.close_valid = 0;
    }

    void unpin(uint64_t handle)
    {
        while (!dut.unpin_ready) tick();
        dut.unpin_valid = 1;
        dut.unpin_handle = handle;
        tick();
        if (TEST_SPLIT) {
            dut.unpin_valid = 0;
            for (int i=0; i<5; ++i) tick();
        }
        assert(!dut.unpin_error);
        trace << cycle - (TEST_SPLIT ? 5 : TEST_INTERVAL - 1) << " unpin " << handle << '\n';
        dut.unpin_valid = 0;
    }

    void tick()
    {
        assert(cycle < 100000 * TEST_INTERVAL);
        cycle += TEST_INTERVAL;
        dut.clk = 0;
        dut.eval();
        if (dut.rst_n && !TEST_SPLIT) assert(dut.unpin_ready && dut.close_ready);
        const bool stalled = dut.translation_valid && !dut.translation_ready;
        for (unsigned i = 0; i < TEST_INTERVAL; ++i) {
            if (i && dut.rst_n) {
                if (!dut.translation_ready && stalled) assert(dut.translation_valid);
                assert(!dut.pin_ready && !dut.reserve_ready && !dut.descriptor_ready);
                assert(!dut.close_ready && !dut.unpin_ready && !dut.free_valid);
            }
#ifdef TEST_VCD
            if (vcd.isOpen()) vcd.dump(vcdTime);
#endif
            dut.clk = 1;
            dut.eval();
#ifdef TEST_VCD
            if (vcd.isOpen()) vcd.dump(vcdTime + 500);
            vcdTime += 1000;
#endif
            dut.clk = 0;
            dut.eval();
        }
        if (TEST_SPLIT && dut.rst_n && stalled) assert(dut.translation_valid);
        if (dut.free_valid)
            trace << cycle << " free " << unsigned(dut.free_frame) << ' ' << unsigned(dut.free_directory) << '\n';
        dut.clk = 0;
        dut.eval();
    }

    void drain()
    {
        for (unsigned i = 0; !dut.empty && i <= frames * 8; ++i) tick();
        assert(dut.empty);
        trace << cycle << " empty\n";
    }

    void expectAvailable(unsigned pages, unsigned entries, bool pending, unsigned borrowable = 0)
    {
        assert(dut.available_pages == pages && dut.available_entries == entries);
        assert(bool(dut.progress_pending) == pending);
        assert(dut.borrowable_pages == borrowable);
        trace << cycle << " available " << pages << ' ' << entries << ' ' << pending << ' ' << borrowable << '\n';
    }

    unsigned spanAddress(unsigned n) const { return slice(dut.translation_addresses, n*21, 21); }
    unsigned spanBytes(unsigned n) const { return slice(dut.translation_bytes, n*22, 22); }
    unsigned firstAddress() const { return slice(dut.translation_addresses, 0, 21); }

    Vltcm_manager dut;
#ifdef TEST_VCD
    VerilatedVcdC vcd;
    vluint64_t vcdTime = 0;
#endif
    uint64_t cycle = 0;

private:
    static unsigned slice(uint64_t value, unsigned start, unsigned width)
    {
        return unsigned(value >> start) & ((1u << width) - 1);
    }

    template<class WordArray>
    static unsigned slice(const WordArray& value, unsigned start, unsigned width)
    {
        const auto offset = start % 32;
        const auto word = start / 32;
        uint64_t bits = uint64_t(value[word]) >> offset;
        if (offset + width > 32) bits |= uint64_t(value[word + 1]) << (32 - offset);
        return unsigned(bits) & ((1u << width) - 1);
    }

    std::ofstream trace;
};

void expect(const Translation& result, unsigned address, unsigned bytes)
{
    assert(result.spans.size() == 1);
    assert(result.spans.front().address == address);
    assert(result.spans.front().bytes == bytes);
}

void exercise(Bench& bench)
{
    const auto one = bench.reserve({{127, dma}});
    const auto two = bench.reserve({{page, dma}});
    assert(one.ready - one.start == (TEST_SINGLE_PAGE_COMMIT ? 8 : TEST_SPLIT ? 26 : 8 * TEST_INTERVAL - 1) && two.start - one.start == (TEST_SINGLE_PAGE_COMMIT ? 9 : TEST_SPLIT ? 27 : 8 * TEST_INTERVAL));
    const auto handle = one.handles.front();
    auto miss = bench.translate(handle + 126, 1);
    expect(miss, 126, 1);
    bench.unpin(handle);
    auto hit = bench.translate(handle, 127);
    expect(hit, 0, 127);
    bench.translate(handle + 126, 2, false);
    bench.close(handle);
    bench.tick();
    assert(!bench.dut.free_valid);
    bench.unpin(handle);
    if (TEST_SPLIT) for (int i=0;i<7;++i) bench.tick();
    bench.tick();
    assert(bench.dut.free_valid && bench.dut.free_directory && bench.dut.free_frame == 0);
    bench.translate(handle, 1, false);
    bench.close(two.handles.front());
    bench.drain();

    // An idle bitmap needs one SCAN cycle for two contiguous pages.
    const auto pair = bench.reserve({{2 * page, dma}});
    assert(pair.ready - pair.start == (TEST_SPLIT ? 31 : 8 * TEST_INTERVAL - 1));
    expect(bench.translate(pair.handles[0], 2 * page), 0, 2 * page);
    bench.unpin(pair.handles[0]);
    bench.close(pair.handles[0]);
    bench.drain();

    // Eight earlier one-page holes precede a sufficiently large run.
    const auto holes = bench.reserve(std::vector<Request>(16, {page}));
    for (unsigned i = 0; i < holes.handles.size(); i += 2) bench.close(holes.handles[i]);
    const auto pairAfterHoles = bench.reserve({{2 * page, dma}});
    assert(pairAfterHoles.ready - pairAfterHoles.start == (TEST_SPLIT ? 95 : 16 * TEST_INTERVAL - 1));
    expect(bench.translate(pairAfterHoles.handles[0], 2 * page), 16 * page, 2 * page);
    bench.unpin(pairAfterHoles.handles[0]);
    bench.close(pairAfterHoles.handles[0]);
    for (unsigned i = 1; i < holes.handles.size(); i += 2) bench.close(holes.handles[i]);
    bench.drain();

    const auto prefix = bench.reserve({{(frames / 2 + 63) * page}}).handles.front();
    const auto acrossWord = bench.reserve({{2 * page, dma}}).handles.front();
    const auto upperSingle = bench.reserve({{page, dma}}).handles.front();
    expect(bench.translate(acrossWord, 2 * page), (frames / 2 + 63) * page, 2 * page);
    bench.unpin(acrossWord);
    expect(bench.translate(upperSingle, page), (frames / 2 + 65) * page, page);
    bench.unpin(upperSingle);
    bench.close(upperSingle);
    bench.close(acrossWord);
    bench.close(prefix);
    bench.drain();

    const auto full = bench.reserve({{capacity}}).handles.front();
    bench.reserve({{1}}, pages);
    expect(bench.translate(full + capacity - 1, 1), capacity - 1, 1);
    bench.unpin(full);
    bench.close(full);
    bench.drain();

    std::vector<uint64_t> directoryHandles;
    for (unsigned first = 0; first < entries; first += 16) {
        const auto count = std::min(16u, entries - first);
        const auto result = bench.reserve(std::vector<Request>(count, {page}));
        directoryHandles.insert(directoryHandles.end(), result.handles.begin(), result.handles.end());
        for (unsigned i = 0; i < count; ++i) {
            const auto handle = result.handles[i];
            assert(((handle >> 21) & slotMask) == first + i);
            expect(bench.translate(handle, 1), (first + i) * page, 1);
        }
        for (auto h : result.handles) bench.unpin(h);
    }
    bench.expectAvailable(frames - entries, 0, false);
    bench.reserve({{1}}, directory);
    if (entries < slotMask + 1)
        bench.translate((directoryHandles.front() & ~(uint64_t(slotMask) << 21)) |
                            (uint64_t(entries) << 21), 1, false);
    // The last directory slot stays occupied until its last pin releases.
    const auto last = directoryHandles.back();
    expect(bench.translate(last, 1), (entries - 1) * page, 1);
    bench.close(last);
    bench.reserve({{page, dma}}, directory);
    bench.unpin(last);
    const auto replacement = bench.reserve({{page, dma}}).handles.front();
    assert(replacement != last && ((replacement >> 21) & slotMask) == entries - 1);
    bench.translate(last, 1, false);
    expect(bench.translate(replacement, 1), (entries - 1) * page, 1);
    bench.unpin(replacement);
    directoryHandles.back() = replacement;
    for (auto h : directoryHandles) bench.close(h);
    bench.drain();
    bench.expectAvailable(frames, entries, false);

    const auto protectedObjects = bench.reserve({{capacity - 2 * page}}, granted, {{2 * page, weight}}, 1);
    bench.reserve({{page, dma}}, pages);
    const auto workspace = bench.reserve({{2 * page, weight}}, granted, {}, 2);
    expect(bench.translate(workspace.handles[0] + page, 1), capacity - page, 1);
    bench.unpin(workspace.handles[0]);
    bench.close(workspace.handles[0]);
    bench.close(protectedObjects.handles[0]);
    bench.drain();

    constexpr unsigned unprotected = frames - 64 - 128;
    const auto activation = bench.reserve({{64 * page}}, granted, {{128 * page, weight}}, 1, 1, 1);
    bench.expectAvailable(unprotected, entries - 2, true, 128);
    bench.reserve({{unprotected * page}}, pages, {}, 0, 1, 1);
    auto landing = bench.reserve({{landingBytes, dma}}).handles.front();
    bench.expectAvailable(unprotected - landingPages, entries - 3, true, 128);
    const auto accumulator = bench.reserve({{128 * page, weight}}, granted, {}, 2);
    bench.expectAvailable(unprotected - landingPages, entries - 3, false);
    bench.close(activation.handles.front());
    if (TEST_SPLIT) for (int i=0;i<7;++i) bench.tick();
    bench.tick();
    bench.expectAvailable(unprotected - landingPages + 1, entries - 3, false);
    for (unsigned i = 0; i < (TEST_SPLIT ? 126 : 63); ++i) bench.tick();
    bench.expectAvailable(unprotected + 64 - landingPages, entries - 2, false);
    bench.close(accumulator.handles.front());
    bench.close(landing);
    bench.drain();

    const auto producer = bench.reserve({{64 * page}}, granted, {{128 * page, weight}}, 1);
    bench.reserve({{2 * page, weight, 8, 0, true}, {unprotected * page}}, pages);
    bench.expectAvailable(unprotected, entries - 2, true, 128);
    const auto mixed = bench.reserve({{2 * page, weight, 8, 0, true}, {(unprotected - landingPages) * page}});
    bench.expectAvailable(landingPages, entries - 4, true, 126);
    expect(bench.translate(mixed.handles[0], 1), 64 * page, 1);
    bench.close(mixed.handles[0]);
    bench.reserve({{128 * page, weight}}, pages, {}, 2);
    bench.expectAvailable(landingPages, entries - 4, true, 126);
    bench.unpin(mixed.handles[0]);
    const auto claimed = bench.reserve({{128 * page, weight}}, granted, {}, 2);
    expect(bench.translate(claimed.handles[0], 1), 64 * page, 1);
    bench.unpin(claimed.handles[0]);
    bench.close(producer.handles.front());
    bench.close(mixed.handles[1]);
    bench.close(claimed.handles[0]);
    bench.drain();

    // The TE already owns four C tiles. Protect the remaining 112 shared pages
    // while allowing one extra 16-page output and keeping a DMA landing slot.
    const auto prior = bench.reserve({{(frames - 208) * page}});
    const auto splitC = bench.reserve({{64 * page}}, granted, {{112 * page, weight}}, 1, 1, 1);
    bench.expectAvailable(32, entries - 3, true, 112);
    const auto temporary = bench.reserve({{16 * page, weight, 8, 0, true}, {16 * page}});
    auto dmaLanding = bench.reserve({{landingBytes, dma}}).handles.front();
    bench.expectAvailable(16 - landingPages, entries - 6, true, 96);
    bench.reserve({{112 * page, weight}}, pages, {}, 2);
    bench.close(temporary.handles[0]);
    const auto compactC = bench.reserve({{112 * page, weight}}, granted, {}, 2);
    expect(bench.translate(compactC.handles[0] + 111 * page, page), (frames - 33) * page, page);
    bench.unpin(compactC.handles[0]);
    for (const auto handle : {prior.handles.front(), splitC.handles.front(),
                              temporary.handles[1], dmaLanding, compactC.handles.front()})
        bench.close(handle);
    bench.drain();

    const auto block = capacity / 4;
    const auto filled = bench.reserve({{block}, {block}, {block}, {block}});
    bench.close(filled.handles[0]);
    bench.close(filled.handles[2]);
    // The failed transaction first allocates a page in its trial bitmap.
    bench.reserve({{page}, {block + page, weight, 1}}, fragmented);
    const auto split = bench.reserve({{2 * block - 7, weight, 2}});
    const auto crossing = bench.translate(split.handles[0] + block - 1, 2);
    assert(crossing.spans.size() == 2 && crossing.latency >= 2);
    assert(crossing.spans[0].address == block - 1 && crossing.spans[0].bytes == 1);
    assert(crossing.spans[1].address == 2 * block && crossing.spans[1].bytes == 1);
    bench.unpin(split.handles[0]);
    bench.translate(split.handles[0] + 2 * block - 7, 1, false);
    bench.close(split.handles[0]);
    bench.close(filled.handles[1]);
    bench.close(filled.handles[3]);
    bench.drain();

    auto striped = bench.reserve(std::vector<Request>(16, {page}));
    auto stripTail = bench.reserve({{capacity - 16 * page}}).handles.front();
    for (size_t i = 0; i < striped.handles.size(); i += 2) bench.close(striped.handles[i]);
    if (TEST_SEGMENTS < 8) bench.reserve({{(TEST_SEGMENTS + 1) * page}}, fragmented);
    const auto many = bench.reserve({{TEST_SEGMENTS * page}});
    const auto translated = bench.translate(many.handles[0], TEST_SEGMENTS * page);
    assert(translated.spans.size() == TEST_SEGMENTS);
    for (unsigned i = 0; i < TEST_SEGMENTS; ++i) {
        assert(translated.spans[i].address == 2 * i * page);
        assert(translated.spans[i].bytes == page);
    }
    bench.unpin(many.handles[0]);
    bench.close(many.handles[0]);
    for (size_t i = 1; i < striped.handles.size(); i += 2) bench.close(striped.handles[i]);
    bench.close(stripTail);
    bench.drain();

    // The largest observed Prefill transactions contain six objects and four trial descriptors.
    const auto batch = bench.reserve({{4 * page}, {8 * page, weight}, {page, dma},
                                     {8 * page, weight}, {16 * page}, {2 * page}},
                                    granted, {{64 * page}, {8 * page, weight}, {16 * page}, {8 * page}});
    for (auto h : batch.handles) bench.close(h);
    bench.drain();

    const auto previous = bench.reserve({{page, dma}}).handles.front();
    const auto joint = bench.reserve({{8 * page, weight}}, granted, {}, 0, 0, 0, previous);
    bench.unpin(previous);
    bench.close(previous);
    bench.close(joint.handles[0]);
    bench.drain();

    auto base = bench.reserve({{page}}).handles.front();
    expect(bench.translate(base, page), 0, page);
    bench.unpin(base);
    auto tail = bench.reserve({{page, output, 8, base}});
    assert(tail.handles[0] == base + page);
    expect(bench.translate(base + page - 1, 2), page - 1, 2);
    bench.unpin(base);
    const auto guard = bench.reserve({{page}}).handles.front();
    tail = bench.reserve({{page, output, 8, base}});
    assert(tail.handles[0] == base + 2 * page);
    const auto afterGuard = bench.translate(base + 2 * page, page);
    expect(afterGuard, 3 * page, page);
    assert(afterGuard.latency == (TEST_STREAM ? 5 : TEST_SPLIT ? 17 : 3 * TEST_INTERVAL - 1));
    bench.unpin(base);
    bench.close(base);
    bench.close(guard);
    bench.drain();

    std::mt19937 random(7821);
    for (unsigned round = 0; round < 40; ++round) {
        std::vector<Request> requests;
        for (unsigned i = 0; i < round % 6 + 1; ++i)
            requests.push_back({1 + unsigned(random() % (12 * page)), i % 2 == 0 ? dma : output});
        const auto result = bench.reserve(requests);
        unsigned firstPage = 0;
        for (size_t i = 0; i < requests.size(); ++i) {
            const auto bytes = requests[i].bytes;
            const unsigned offset = random() % bytes;
            const auto h = result.handles[i];
            expect(bench.translate(h + offset, 1), firstPage * page + offset, 1);
            bench.unpin(h);
            bench.close(h);
            firstPage += (bytes + page - 1) / page;
        }
        bench.drain();
    }
    // Consecutive accesses without intervening unpins measure actual II.
    const auto run = bench.reserve({{8 * page}}).handles.front();
#if TEST_STREAM
    const auto pinII = bench.burst(run);
#else
    expect(bench.translate(run, 1), 0, 1);
    const auto firstReady = bench.cycle;
    expect(bench.translate(run + 1, 1), 1, 1);
    const auto pinII = bench.cycle - firstReady;
    assert(pinII == (TEST_SPLIT ? 6 : 2 * TEST_INTERVAL));
#endif
    bench.close(run);
    bench.unpin(run);
    assert(!bench.dut.free_valid);
    bench.unpin(run);
    const auto unpinned = bench.cycle;
    while (!bench.dut.free_valid) bench.tick();
    const auto firstFree = bench.cycle;
    assert(firstFree - unpinned == (TEST_SPLIT ? 8 : TEST_INTERVAL));
    assert(bench.dut.free_frame == 7);
    do { bench.tick(); } while (!bench.dut.free_valid);
    const auto freeII = bench.cycle - firstFree;
    assert(freeII == (TEST_SPLIT ? 2 : TEST_INTERVAL));
    assert(bench.dut.free_frame == 6);
    bench.drain();

    std::cout << "page_bytes=" << page << " entries=" << entries << " segments=" << TEST_SEGMENTS
              << " access_interval=" << (TEST_STREAM ? 1 : TEST_SPLIT ? 6 : TEST_INTERVAL)
              << " single_grant_cycles=" << one.ready - one.start
              << " single_ii_cycles=" << two.start - one.start
              << " pair_grant_cycles=" << pair.ready - pair.start
              << " pair_after_eight_holes_cycles=" << pairAfterHoles.ready - pairAfterHoles.start
              << " pin_ii_cycles=" << pinII << " run_free_ii_cycles=" << freeII
              << " translation_miss_cycles=" << miss.latency << " translation_hit_cycles=" << hit.latency
              << " split_lookup_cycles=" << crossing.latency << " directed_randomized=PASS\n";
}

#if TEST_STREAM
// Make every prefix observable. Descending holes force the same
// logical and physical ordering, with one guard page between runs.
void checkUnequalRuns()
{
    Bench b("/dev/null");
    std::vector<Request> requests;
    unsigned pages = 0;
    for (unsigned n = TEST_SEGMENTS; n; --n) {
        requests.push_back({n * page});
        requests.push_back({page});
        pages += n;
    }
    const auto blocks = b.reserve(requests);
    const auto tail = b.reserve({{capacity - (pages + TEST_SEGMENTS)*page}}).handles.front();
    for (unsigned i=0; i<TEST_SEGMENTS; ++i) b.close(blocks.handles[2*i]);
    const auto handle = b.reserve({{pages*page}}).handles.front();
    std::mt19937 rng(3658);
    for (unsigned t=0; t<4096; ++t) {
        const unsigned start = t ? rng() % (pages*page) : 0;
        const unsigned end = t ? start + 1 + rng() % (pages*page-start) : pages*page;
        const auto result = b.translate(handle+start, end-start);
        assert(result.latency == 5);
        unsigned base = 0, span = 0;
        for (unsigned i=0; i<TEST_SEGMENTS; ++i) {
            const unsigned stop = base + (TEST_SEGMENTS-i)*page;
            const auto left = std::max(base, start), right = std::min(stop, end);
            if (left < right) {
                const auto& actual = result.spans.at(span++);
                assert(actual.address == left + i*page && actual.bytes == right-left);
            }
            base = stop;
        }
        assert(result.spans.size() == span);
        b.unpin(handle);
    }
    b.close(handle);
    for (unsigned i=0; i<TEST_SEGMENTS; ++i) b.close(blocks.handles[2*i+1]);
    b.close(tail);
    b.drain();
    std::cout << "unequal_runs=4096 PASS\n";
}

// Hold the head while later lanes complete, including invalid generations.
void checkStream()
{
    Bench b("/dev/null");
    auto& d = b.dut;
    const auto holes = b.reserve(std::vector<Request>(2 * TEST_SEGMENTS, {page}));
    const auto rest = b.reserve({{capacity - 2 * TEST_SEGMENTS * page}}).handles.front();
    for (unsigned i=0; i<TEST_SEGMENTS; ++i) b.close(holes.handles[2*i]);
    const auto base = b.reserve({{TEST_SEGMENTS * page - 1}}).handles.front();
    std::mt19937 random(9870);
    struct Trial { uint64_t handle; unsigned offset, bytes; bool error; };
    std::vector<Trial> requests;
    unsigned pins = 0;
    for (unsigned i=0; i<60; ++i) {
        unsigned offset = random() % (TEST_SEGMENTS * page - 1);
        unsigned bytes = 1 + random() % (TEST_SEGMENTS * page - 1 - offset);
        const bool stale = i % 7 == 6;
        const bool outside = i % 9 == 7;
        if (outside) bytes = TEST_SEGMENTS * page - offset;
        requests.push_back({(stale ? holes.handles[0] : base) + offset, offset, bytes, stale || outside});
        if (!stale && !outside) ++pins;
    }
    unsigned sent=0, seen=0, peak=0;
    for (unsigned step=0; step<500 && seen<requests.size(); ++step) {
        d.pin_valid = sent < requests.size();
        if (d.pin_valid) {
            d.pin_handle = requests[sent].handle;
            d.pin_bytes = requests[sent].bytes;
        }
        d.translation_ready = step >= 15 && (random() % 3 != 0);
        d.eval();
        if (d.pin_valid && d.pin_ready) ++sent;
        if (d.translation_valid) {
            assert(seen < sent);
            const auto& q = requests[seen];
            assert(bool(d.translation_error) == q.error);
            unsigned n = 0;
            if (!q.error) {
                for (unsigned pos=q.offset; pos<q.offset+q.bytes; ) {
                    const unsigned length = std::min(page - pos%page, q.offset+q.bytes-pos);
                    assert(b.spanAddress(n) == 2*page*(pos/page) + pos%page);
                    assert(b.spanBytes(n) == length);
                    pos += length;
                    ++n;
                }
            }
            assert(n == d.translation_count);
            if (d.translation_ready) ++seen;
        }
        peak = std::max(peak, sent-seen);
        b.tick();
    }
    assert(peak==6 && seen==requests.size());
    d.pin_valid=0;
    d.translation_ready=1;
    b.close(base);
    for (unsigned i=0; i<pins; ++i) b.unpin(base);
    for (unsigned i=0; i<TEST_SEGMENTS; ++i) b.close(holes.handles[2*i+1]);
    b.close(rest);
    b.drain();
    std::cout << "stream_order=PASS mixed_spans=60 peak_pending=" << peak << "\n";
}
#endif

#if TEST_SINGLE_PAGE_COMMIT
void checkSinglePageCommit()
{
    Bench b("/dev/null");
    std::vector<uint64_t> handles;
    uint64_t last = 0;
    // The directory and bitmap must both be visible at the next handshake.
    for (unsigned i = 0; i < entries; ++i) {
        const auto one = b.reserve({{i % 2 ? page : 127, dma}});
        assert(one.ready - one.start == 8);
        if (i) assert(one.start - last == 9);
        last = one.start;
        handles.push_back(one.handles.front());
    }
    b.reserve({{1, dma}}, directory);
    for (unsigned i = 0; i < entries; ++i) {
        expect(b.translate(handles[i], 1), i * page, 1);
        b.unpin(handles[i]);
        b.close(handles[i]);
    }
    b.drain();
    const auto producer = b.reserve({{page}}, granted, {{2 * page, weight}}, 1);
    const auto landing = b.reserve({{page, dma}}, granted, {}, 0, 1, 1,
                                   producer.handles.front());
    assert(landing.ready - landing.start == 8);
    b.unpin(producer.handles.front());
    expect(b.translate(landing.handles.front(), page), 3 * page, page);
    b.unpin(landing.handles.front());
    const auto claim = b.reserve({{2 * page, weight}}, granted, {}, 2);
    expect(b.translate(claim.handles.front(), page), page, page);
    b.unpin(claim.handles.front());
    b.close(claim.handles.front());
    b.close(landing.handles.front());
    b.close(producer.handles.front());
    b.drain();
    std::cout << "back_to_back_dma=" << entries << " protected_overlap=PASS\n";
}
#endif

#if TEST_SPLIT
// Exercise overlap outside the automatic-response SST replay. The sender
// drops valid immediately after acceptance and may change the payload.
void checkOverlap()
{
    Bench b("/dev/null");
    auto& d = b.dut;
    const auto a = b.reserve({{16 * page}}).handles.front();
    const auto second = b.reserve({{page}}).handles.front();
    expect(b.translate(a, 1), 0, 1);
    d.unpin_valid = 1;
    d.close_valid = 1;
    d.pin_valid = 1;
    d.unpin_handle = a;
    d.close_handle = a;
    d.pin_handle = a;
    d.pin_bytes = 1;
    d.translation_ready = 1;
    d.eval();
    assert(!d.pin_ready && d.close_ready && d.unpin_ready);
    d.pin_handle = second;
    d.eval();
    assert(d.pin_ready);
    b.tick();
    d.pin_valid = d.close_valid = d.unpin_valid = 0;
    d.pin_handle = d.close_handle = d.unpin_handle = 0;
    d.pin_bytes = 0;
    d.translation_ready = 0;
    for (int i = 0; i < 5; ++i) b.tick();
    assert(d.translation_valid && !d.translation_error && !d.close_error && !d.unpin_error);
    const auto start = b.cycle;
    // A blocked translation must not stall the independent return port.
    for (unsigned n = 1; n <= 38; ++n) {
        assert(!d.reserve_ready);
        b.tick();
        assert(d.translation_valid && !d.pin_ready);
        assert(b.firstAddress() == 16 * page);
        const bool release = n >= 8 && n % 2 == 0;
        assert(bool(d.free_valid) == release);
        if (release) assert(d.free_frame == 15 - (n - 8) / 2);
        assert(bool(d.free_directory) == (n == 38));
    }
    assert(b.cycle == start + 38 && d.reserve_ready);
    d.translation_ready = 1;
    b.tick();
    assert(!d.translation_valid);
    b.unpin(second);
    // A grant held for several access intervals cannot be overwritten.
    d.grant_ready = 0;
    const auto third = b.reserve({{page}}).handles.front();
    b.close(second);
    while (!d.free_valid) {
        assert(d.grant_valid && !d.reserve_ready);
        assert((uint64_t(d.grant_handles[1]) << 32 | d.grant_handles[0]) == third);
        b.tick();
    }
    assert(d.free_frame == 16 && d.free_directory);
    d.grant_ready = 1;
    b.tick();
    assert(!d.grant_valid);
    b.close(third);
    b.drain();
    std::cout << "simultaneous_pin_close_unpin=PASS response_stalls=PASS\n";
}
#endif
}

int main(int argc, char** argv)
{
    assert(argc == 2 || argc == 3);
    Verilated::commandArgs(argc, argv);
#ifdef TEST_VCD
    Verilated::traceEverOn(true);
#endif
    Bench bench(argv[1], argc == 3 ? argv[2] : nullptr);
    exercise(bench);
#if TEST_SINGLE_PAGE_COMMIT
    checkSinglePageCommit();
#endif
#if TEST_STREAM
    checkStream();
    checkUnequalRuns();
#endif
#if TEST_SPLIT
    checkOverlap();
#endif
#ifdef TEST_VCD
    bench.vcd.close();
#endif
}
