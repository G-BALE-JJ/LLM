#pragma once

#include <array>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <vector>

namespace SST::Golem::Hybrid {

// One acknowledged primary descriptor per worker. Patches always include
// the predecessor task ID. Secondary-lane traffic never modifies this state.
// The top 24 mask bits are reserved, so corrupt masks can be rejected.
struct PersistentDescriptor {
    using Words = std::array<uint64_t, 40>;
    using Bytes = std::vector<uint8_t>;

    static Bytes encode(const Words& prior, const Words& next) {
        uint64_t changed = 0;
        for (size_t i = 0; i < next.size(); ++i)
            if (next[i] != prior[i]) changed |= uint64_t{1} << i;
        const auto count = size_t(__builtin_popcountll(changed));
        if (count + 2 >= next.size()) return {};
        Bytes result((count + 2)*sizeof(uint64_t));
        std::memcpy(result.data(), &prior[39], 8);
        std::memcpy(result.data()+8, &changed, 8);
        size_t pos=16;
        for (size_t i=0; i<next.size(); ++i)
            if (changed & (uint64_t{1} << i)) {
                std::memcpy(result.data()+pos, &next[i], 8);
                pos+=8;
            }
        return result;
    }

    static Words resume(const Words& prior, const Bytes& bytes) {
        if (bytes.size()<16 || bytes.size()>=sizeof(prior))
            throw std::invalid_argument("invalid continuation length");
        uint64_t id, mask;
        std::memcpy(&id, bytes.data(), 8);
        std::memcpy(&mask, bytes.data()+8, 8);
        if (id!=prior[39] || (mask>>40) || bytes.size()!=size_t(2+__builtin_popcountll(mask))*8)
            throw std::invalid_argument("stale or malformed continuation");
        auto next=prior;
        size_t pos=16;
        for (size_t i=0; i<next.size(); ++i)
            if (mask & (uint64_t{1} << i)) {
                std::memcpy(&next[i], bytes.data()+pos, 8);
                pos+=8;
            }
        return next;
    }
};

} // namespace SST::Golem::Hybrid
