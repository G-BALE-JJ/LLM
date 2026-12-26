#ifndef GOLEM_LTCM_MANAGER_H
#define GOLEM_LTCM_MANAGER_H

#include <sst/core/subcomponent.h>
#include <algorithm>
#include <array>
#include <bitset>
#include <cstdint>
#include <fstream>
#include <vector>

namespace SST::Golem {

// A handle encodes its directory slot and generation. The bottom 21 bits
// remain available for arithmetic within the logical object.
class LTCMManager : public SubComponent {
public:
    SST_ELI_REGISTER_SUBCOMPONENT_API(SST::Golem::LTCMManager)
    static constexpr size_t pageBytes = 4096;
    static constexpr size_t frames = 512;
    static constexpr size_t capacity = pageBytes * frames;
    static constexpr size_t slots = 64;
    static constexpr unsigned offsetBits = 21;
    static constexpr uint64_t offsetMask = (uint64_t{1} << offsetBits) - 1;
    static constexpr uint64_t handleBit = uint64_t{1} << 63;

    enum class Use { Activation, Weight, Accumulator, Score, KV, DMA, Output, Cohort };
    struct Request {
        size_t bytes;
        Use use;
        unsigned segments = 8;
        uint64_t extendHandle = 0;
        bool borrow = false;
        int8_t lease = -1; // Index in the manager-local workspace table.
    };
    struct Span {
        size_t physical;
        size_t bytes;
    };

    LTCMManager(ComponentId_t id, Params& params) : SubComponent(id) {}

    enum class ReserveResult { Granted, Busy, Directory, Pages, Segments, Invalid };
    enum class DirectoryLimit { Physical, Workspace, Headroom };
    enum class Progress { Check, Protect, Claim };
    struct Available {
        size_t pages, entries;
        bool progressPending;
        size_t borrowablePages;
    };
    virtual Available available() const = 0;

    bool reserve(const std::vector<Request>& requests, size_t headroom,
                 std::vector<uint64_t>& handles, uint64_t& grantCycle) {
        const size_t directoryHeadroom = headroom > 16 ? 24 : headroom;
        return reserveDetailed(requests, headroom, directoryHeadroom, handles, grantCycle)
            == ReserveResult::Granted;
    }
    // Headroom counts 4 KiB units so existing byte budgets survive a page-size change.
    virtual ReserveResult reserveDetailed(const std::vector<Request>& requests,
                         size_t pageHeadroom, size_t directoryHeadroom,
                         std::vector<uint64_t>& handles, uint64_t& grantCycle,
                         const std::vector<Request>& progress = {},
                         Progress mode = Progress::Check, size_t minimumPages = 0) = 0;
    struct LeaseStats {
        uint64_t hits = 0, cold = 0, parks = 0, evictions = 0, drains = 0;
    };
    virtual bool workspaceReuseEnabled() const { return false; }
    virtual bool requestWorkspaceDrain() { return false; }
    virtual bool workspaceDrainPending() const { return false; }
    virtual LeaseStats workspaceStats() const { return {}; }
    virtual bool hasReclaimableObject() const = 0;
    virtual size_t allocationPageBytes() const = 0;
    virtual size_t directoryEntries() const = 0;
    virtual uint64_t reclaimedFrames() const = 0;
    virtual DirectoryLimit directoryLimit() const = 0;
    virtual size_t liveDmaEntries() const = 0;
    virtual bool canReserve() const = 0;
    virtual bool valid(uint64_t handle, size_t bytes) const = 0;
    virtual bool allocated(uint64_t handle) const = 0;
    virtual bool ready(uint64_t handle) const = 0;
    virtual size_t pin(uint64_t handle, size_t bytes, std::array<Span, 8>& spans,
                       uint64_t& readyCycle) = 0;
    virtual void unpin(uint64_t handle) = 0;
    virtual void close(uint64_t handle) = 0;
    virtual void tick(uint64_t cycle) = 0;
    virtual bool empty() const = 0;
    virtual void report(std::ostream& out, unsigned worker) const = 0;
    virtual void enableTrace(const std::string& path) = 0;
    virtual void directorySnapshot(std::ostream& out) const = 0;
    virtual void frameSnapshot(std::ostream& out) const = 0;
};

class LTCMPageManager final : public LTCMManager {
public:
    SST_ELI_REGISTER_SUBCOMPONENT(LTCMPageManager, "golem", "LTCMManager",
        SST_ELI_ELEMENT_VERSION(1,0,0), "Generation-tagged LTCM frame manager",
        SST::Golem::LTCMManager)
    SST_ELI_DOCUMENT_PARAMS(
        {"max_segments", "Maximum physical runs per object", "8"},
        {"page_bytes", "Allocation frame size in bytes", "4096"},
        {"directory_entries", "Number of active object slots", "64"},
        {"length_encoding", "Object length representation (bytes or tail)", "bytes"},
        {"slot_reuse_enable", "Model the validated 16-entry compiler-numbered lease table", "0"},
        {"rtl_direct", "Compatibility preset for stream with single-page commit", "0"},
        {"single_page_commit", "Commit eligible CHECK descriptors early (defaults to rtl_direct)", "0"},
        {"rtl_stream", "One ordered all-segment translation per cycle", "1"},
        {"rtl_split", "Independent allocation, run retirement and access sequencers", "0"},
        {"rtl_mode_fixed_interval", "Use fixed-interval RTL issue and completion edges", "0"},
        {"rtl_timing", "Use the 4 KiB Verilator-calibrated controller timing", "1"},
        {"ports", "Maximum in-flight translation and data transactions", "64"},
        {"fast_single_frame", "Use the two-stage priority encoder for single-frame allocation", "1"})

    LTCMPageManager(ComponentId_t id, Params& params);
    ReserveResult reserveDetailed(const std::vector<Request>& requests,
                 size_t pageHeadroom, size_t directoryHeadroom,
                 std::vector<uint64_t>& handles, uint64_t& grantCycle,
                 const std::vector<Request>& progress = {},
                 Progress mode = Progress::Check, size_t minimumPages = 0) override;
    bool workspaceReuseEnabled() const override { return reuseEnabled_; }
    bool requestWorkspaceDrain() override;
    bool workspaceDrainPending() const override { return drainPending_; }
    LeaseStats workspaceStats() const override { return leases_; }
    bool hasReclaimableObject() const override;
    Available available() const override;
    size_t allocationPageBytes() const override { return pageBytes_; }
    size_t directoryEntries() const override { return objects_.size(); }
    uint64_t reclaimedFrames() const override { return reclaimedFrames_; }
    DirectoryLimit directoryLimit() const override { return directoryLimit_; }
    size_t liveDmaEntries() const override { return liveDmaEntries_; }
    enum class ReserveBlock { None, IssueEdge, PendingAllocation, ReclaimCommit, Retiring };
    ReserveBlock reserveBlock() const {
        if (drainPending_ || evictionPending_ || victim_ >= 0) return ReserveBlock::Retiring;
        if (!split_ && !issueEdge()) return ReserveBlock::IssueEdge;
        if (cycle_ < allocationAvailable_) return ReserveBlock::PendingAllocation;
        if (rtlTiming_ && reclaimedThisCycle_) return ReserveBlock::ReclaimCommit;
        if (retiring_) return ReserveBlock::Retiring;
        return ReserveBlock::None;
    }
    bool canReserve() const override { return reserveBlock() == ReserveBlock::None; }
    bool valid(uint64_t handle, size_t bytes) const override;
    bool allocated(uint64_t handle) const override { return lookup(handle) != nullptr; }
    bool ready(uint64_t handle) const override;
    size_t pin(uint64_t handle, size_t bytes, std::array<Span, 8>& spans,
               uint64_t& readyCycle) override;
    void unpin(uint64_t handle) override;
    void close(uint64_t handle) override;
    void tick(uint64_t cycle) override;
    bool empty() const override { return occupied_ == 0 && progressEntries_ == 0; }
    void report(std::ostream& out, unsigned worker) const override;
    void enableTrace(const std::string& path) override;
    void directorySnapshot(std::ostream& out) const override;
    void frameSnapshot(std::ostream& out) const override;

private:
    static constexpr size_t maxSlots = 128;
    static constexpr size_t maxFrames = capacity / 1024;
    using FrameBitmap = std::bitset<maxFrames>;
    struct Run { unsigned first = 0, count = 0; };
    struct Object {
        uint64_t generation = 0;
        uint64_t visible = 0;
        uint64_t extensionVisible = 0;
        size_t extensionOffset = capacity;
        // Total bytes, or the number of padding bytes in the final frame.
        size_t length = 0;
        unsigned pins = 0;
        unsigned count = 0;
        uint64_t retireAfter = 0;
        bool closing = false;
        bool parked = false;
        int8_t lease = -1;
        Use use = Use::DMA;
        std::array<Run, 8> runs{};
    };
    struct CacheEntry {
        uint64_t handle = 0;
        size_t logical = 0;
        Span span{};
    };

    const Object* lookup(uint64_t handle) const;
    Object& checked(uint64_t handle);
    unsigned slot(uint64_t handle) const { return (handle >> offsetBits) & slotMask_; }
    uint64_t makeHandle(size_t slot, uint64_t generation) const;
    size_t logicalBytes(const Object& object) const;
    void setLength(Object& object, size_t bytes) const;

    size_t pageBytes_;
    size_t frames_;
    unsigned slotBits_ = 0;
    unsigned slotMask_ = 0;
    bool tailLength_;
    std::vector<Object> objects_;
    FrameBitmap busy_;
    FrameBitmap progressFrames_;
    FrameBitmap usableFrames_;
    size_t progressEntries_ = 0;
    size_t borrowedFrames_ = 0;
    uint64_t borrowedArea_ = 0;
    DirectoryLimit directoryLimit_ = DirectoryLimit::Physical;
    std::array<CacheEntry, 4> cache_{};
    unsigned replace_ = 0;
    static constexpr size_t leaseEntries = 16;
    std::array<int, leaseEntries> leaseDirectory_{};
    bool reuseEnabled_;
    LeaseStats leases_;
    uint64_t nextLeasePark_ = UINT64_MAX;
    uint64_t nextVictimLookup_ = UINT64_MAX;
    uint64_t evictionStart_ = UINT64_MAX;
    int victim_ = -1;
    int victimCandidate_ = -1;
    int indexedLease_ = -1;
    unsigned victimCursor_ = 0;
    bool noVictimsSampled_ = false;
    bool evictionPending_ = false;
    bool drainPending_ = false;
    void serviceLeases();
    void expireLease(int directory);
    unsigned maxSegments_;
    bool fastSingleFrame_;
    bool rtlTiming_;
    bool singlePageCommit_;
    uint64_t singleGrants_ = 0, singleDma_ = 0, singleDmaCycles_ = 0;
    bool stream_;
    bool split_;
    uint64_t lastIssue_ = UINT64_MAX;
    uint64_t waitPublish_ = 0, waitExtend_ = 0, waitCredit_ = 0;
    uint64_t waitPort_ = 0, waitPhase_ = 0, waitWalker_ = 0;
    unsigned interval_;
    // Each live slot can have one pending close, and each outstanding pin
    // owns a completion credit. Both ports serialize in arrival order.
    uint64_t closePort_ = 0, unpinPort_ = 0;
    std::array<uint64_t, 64> releaseAt_{};
    unsigned releaseRead_ = 0, releaseWrite_ = 0;
    uint64_t enqueue(uint64_t& port);
    size_t retiringSlot_ = 0;
    uint64_t retireCycle_ = 0, nextSelection_ = UINT64_MAX;
    bool retiring_ = false;
    // A one-cycle issue interval still needs delayed credit return and reclamation.
    bool stagedCompletion() const { return stream_ || interval_ > 1; }
    bool issueEdge() const { return stream_ || interval_ == 1 || cycle_ % interval_ == 1; }
    // A request sampled on phase zero commits on the final edge.
    uint64_t latency(uint64_t steps) const { return split_ ? steps : steps * interval_ + interval_ - 1; }
    bool reclaimedThisCycle_ = false;
    std::ofstream trace_;
    std::array<uint64_t, 8> roleArea_{};
    std::array<size_t, 8> roleFrames_{};
    uint64_t allocatorBusyCycles_ = 0;
    uint64_t allocationBackpressure_ = 0;
    unsigned ports_;
    unsigned inFlight_ = 0;
    size_t occupied_ = 0, liveBytes_ = 0, peak_ = 0;
    size_t peakDirectoryEntries_ = 0;
    size_t liveDmaEntries_ = 0;
    uint64_t cycle_ = 0, allocationAvailable_ = 0, lookupAvailable_ = 0;
    uint64_t occupiedArea_ = 0, payloadArea_ = 0;
    uint64_t reclaimedFrames_ = 0;
    uint64_t allocations_ = 0, closes_ = 0, contiguousMisses_ = 0;
    uint64_t capacityMisses_ = 0, directoryMisses_ = 0, segmentMisses_ = 0;
    uint64_t grantCycles_ = 0, maxGrantCycles_ = 0, multiRunObjects_ = 0;
    uint64_t scans_ = 0, translated_ = 0, cacheHits_ = 0, translationBackpressure_ = 0;
};

}
#endif
