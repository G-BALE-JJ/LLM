#include <array>
#include <cassert>
#include <iostream>

#include <sst/elements/golem/computeunit/multiPrecisionComputeUnit.h>
#include <sst/elements/golem/computeunit/peTiming.h>
#ifndef TILEMC_REFERENCE
#include <sst/elements/golem/tileunit/hostProjection.h>
#include <sst/elements/golem/tileunit/tileUnit.h>
#endif

using namespace SST::Golem;
using Mode = XTileMC::ComputeMode;

template<size_t K>
float checkDot(const std::array<float, K>& a, size_t validK, float seed, float expected) {
    // Fill unused lanes with 1 so the odd tail will fail if it is evaluated.
    std::array<uint32_t, (K + 1) / 2> packedA, packedB;
    packedA.fill(0x3c003c00u);
    packedB.fill(0x3c003c00u);
    for (size_t k = 0; k < validK; ++k) {
        const auto shift = 16 * (k % 2);
        packedA[k / 2] = (packedA[k / 2] & ~(0xffffu << shift)) |
            (uint32_t(golem_float_to_fp16(a[k])) << shift);
    }
    const size_t packets = (validK + 1) / 2;
    const auto bits = MultiPrecisionComputeUnit{}.dotPackets(
        Mode::Fp16, packedA.data(), packedB.data(), packets, validK, floatToBits(seed));
    assert(bits == floatToBits(expected));
#ifndef TILEMC_REFERENCE
    std::array<float, K> b;
    b.fill(1);
    const float hybrid = MultiPrecisionComputeUnit::dotTwoLanes(
        [&a](size_t k) { return a[k]; }, [&b](size_t k) { return b[k]; }, validK, seed);
    assert(floatToBits(hybrid) == bits);
#if defined(__x86_64__) && defined(__GNUC__)
    if (hostProjectionEnabled()) {
        std::array<float, K * 8> matrix;
        std::array<float, 8> c;
        for (size_t row = 0; row < c.size(); ++row)
            std::copy(a.begin(), a.end(), matrix.begin() + row * K);
        c.fill(seed);
        hostProjectionTwoLane(matrix.data(), b.data(), c.data(), 8, K, validK, true);
        for (float result : c) assert(floatToBits(result) == bits);
    }
#endif
#endif
    std::cout << "K=" << validK << " packets=" << packets
              << " cycles=" << peTiming(Mode::Fp16).completionCycles(packets)
              << " fp32=0x" << std::hex << bits << " fp16=0x" << golem_float_to_fp16(expected)
              << std::dec << '\n';
    return floatFromBits(bits);
}

int main() {
    const std::array<float, 128> a = {32768, 1.f/1024, -32768, 1.f/4096, 1};
    const float expected = 1 + 5.f/4096;
    const float first = checkDot(a, 64, 0, expected);
    assert(golem_float_to_fp16(first) == 0x3c01u);
    checkDot(a, 128, 0, expected);
    // Serialize C across a K window as the Hybrid path does.
    const std::array<float, 4> tail = {32768, -1, -32768, 42};
    const float restored = floatFromBits(floatToBits(first));
    checkDot(tail, 3, restored, 0);
    assert(peTiming(Mode::Fp16).completionCycles(2) == 6);
    assert(peTiming(Mode::Fp16).completionCycles(32) == 36);
    assert(peTiming(Mode::Fp16).completionCycles(64) == 68);
#ifndef TILEMC_REFERENCE
    std::array<float, 128> b;
    b.fill(1);
    const TileUnit<float> tu(1);
    assert(tu.dot(0, a.data(), b.data(), 64) == 1 + 1.f/4096);
    assert(float(tu.projectionDot(0, a.data(), b.data(), 64)) == 1);
#endif
}
