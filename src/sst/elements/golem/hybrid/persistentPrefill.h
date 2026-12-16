#pragma once

#include <bitset>
#include <cstddef>
#include <algorithm>
#include <array>
#include <cstdint>
#include <stdexcept>

namespace SST::Golem::Hybrid {

// Manager software retains ownership of a bounded set of ordinary LTCM
// handles. An idle entry represents pages still charged to the directory.
// Rebinding changes neither the handle generation nor its exact byte bound.
// Only Q entries carry valid data. All other entries require a fresh write.
template<class Manager>
class PersistentPrefill {
public:
    using Use = typename Manager::Use;
    enum class Group { None, Attention, Ffn };
    using Query = std::array<uint64_t, 5>; // address, M, K, row and column strides
    struct Entry {
        uint64_t handle = 0;
        size_t bytes = 0;
        Use use = Use::Activation;
        Query query{};
        uint64_t since = 0;
        bool isQ() const { return query[1] != 0; }
    };
    struct Stats {
        uint64_t hits = 0, queries = 0, qBytes = 0, scratch = 0, outputs = 0, ffn = 0;
        uint64_t puts = 0, closed = 0, idleByteCycles = 0, usefulByteCycles = 0;
        uint64_t switches = 0, peak = 0, bindings = 0;
    } stats;
    static constexpr size_t capacity = 24;
    static constexpr size_t maxQueries = 8;
    using Mask = std::bitset<capacity>;

    Group group() const { return current_; }
    size_t count() const { return used_; }
    size_t find(const typename Manager::Request& request, const Query& key, const Mask& taken) const {
        if (request.extendHandle || request.borrow) return capacity;
        for (size_t i = 0; i < capacity; ++i) {
            const auto& e = slots_[i];
            if (e.handle && !taken[i] && e.use == request.use && e.bytes == request.bytes &&
                e.query == key) return i;
        }
        return capacity;
    }
    // Commit the selection only after all additional real allocations succeed.
    uint64_t take(size_t slot, uint64_t now) {
        const auto e = remove(slot, now);
        ++stats.hits;
        stats.usefulByteCycles += (now - e.since) * e.bytes;
        if (e.isQ()) {
            ++stats.queries;
            stats.qBytes += e.bytes;
        } else if (current_ == Group::Ffn) ++stats.ffn;
        else if (e.use == Use::Output) ++stats.outputs;
        else ++stats.scratch;
        return e.handle;
    }
    template<class Close>
    void reset(Group group, uint64_t now, Close close) {
        for (size_t i = 0; i < capacity; ++i)
            if (slots_[i].handle) release(i, now, close);
        if (group != current_ && group != Group::None) ++stats.switches;
        current_ = group;
    }
    template<class Close>
    void park(Entry next, size_t queryLimit, uint64_t now, Close close) {
        if (!next.handle || !next.bytes || current_ == Group::None ||
            (next.isQ() && (!queryLimit || queryLimit > maxQueries)))
            throw std::logic_error("invalid Prefill workspace lease");
        size_t free = capacity, oldest = capacity, queries = 0;
        for (size_t i = 0; i < capacity; ++i) {
            const auto& e = slots_[i];
            if (!e.handle) { free = i; continue; }
            if (e.handle == next.handle || (next.isQ() && e.query == next.query))
                throw std::logic_error("duplicate Prefill workspace lease");
            if (e.isQ()) {
                ++queries;
                if (oldest == capacity || e.since < slots_[oldest].since) oldest = i;
            }
        }
        if (next.isQ() && queries >= queryLimit) {
            release(oldest, now, close);
            free = oldest;
        }
        if (free == capacity || (!next.isQ() && used_ - queries >= capacity - maxQueries)) {
            close(next.handle);
            return;
        }
        next.since = now;
        slots_[free] = next;
        ++used_;
        ++stats.puts;
        stats.peak = std::max<uint64_t>(stats.peak, used_);
    }

private:
    Entry remove(size_t i, uint64_t now) {
        auto e = slots_.at(i);
        if (!e.handle || e.since > now) throw std::logic_error("invalid idle Prefill workspace");
        stats.idleByteCycles += (now - e.since) * e.bytes;
        slots_[i] = {};
        --used_;
        return e;
    }
    template<class Close>
    void release(size_t i, uint64_t now, Close close) {
        close(remove(i, now).handle);
        ++stats.closed;
    }
    std::array<Entry, capacity> slots_{};
    size_t used_ = 0;
    Group current_ = Group::None;
};

} // namespace SST::Golem::Hybrid
