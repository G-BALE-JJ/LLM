#include <sst/elements/golem/ltcm/ltcmManager.h>

#include <ostream>
#include <stdexcept>

namespace SST::Golem {

LTCMPageManager::LTCMPageManager(ComponentId_t id, Params& params)
    : LTCMManager(id, params), pageBytes_(params.find<size_t>("page_bytes", pageBytes)),
      reuseEnabled_(params.find<bool>("slot_reuse_enable", false)),
      maxSegments_(params.find<unsigned>("max_segments", 8)),
      fastSingleFrame_(params.find<int>("fast_single_frame", 1) != 0),
      rtlTiming_(params.find<bool>("rtl_timing", true)),
      singlePageCommit_(params.find<bool>("single_page_commit", params.find<bool>("rtl_direct", false))),
      stream_(params.find<bool>("rtl_direct", false) || params.find<bool>("rtl_stream", rtlTiming_ && !params.find<bool>("rtl_split", false) &&
                                             !params.find<bool>("rtl_mode_fixed_interval", false))),
      split_(stream_ || params.find<bool>("rtl_split", false)),
      interval_(stream_ ? 1 : (split_ ? 6 : (params.find<bool>("rtl_mode_fixed_interval", false) ? 8 : 1))),
      ports_(params.find<unsigned>("ports", 64))
{
    if (singlePageCommit_ && !split_)
        throw std::invalid_argument("single_page_commit requires split or stream scheduling");
    if (stagedCompletion() && !rtlTiming_)
        throw std::invalid_argument("Staged LTCM modes require rtl_timing");
    const auto entries = params.find<size_t>("directory_entries", slots);
    const auto encoding = params.find<std::string>("length_encoding", "bytes");
    if (!maxSegments_ || maxSegments_ > 8 || !ports_ || !entries || entries > maxSlots ||
        (pageBytes_ != 1024 && pageBytes_ != 2048 && pageBytes_ != 4096) ||
        (encoding != "bytes" && encoding != "tail"))
        throw std::invalid_argument("Invalid LTCM manager parameters");
    const bool calibratedGeometry = pageBytes_ == pageBytes
        ? ((entries == slots || entries == 96) && (maxSegments_ == 2 || maxSegments_ == 4 || maxSegments_ == 8)) ||
              (entries == 72 && maxSegments_ == 4)
        : pageBytes_ == 2048 && entries == 96 && maxSegments_ == 4;
    if (rtlTiming_ && (!calibratedGeometry || encoding != "bytes" || !fastSingleFrame_ || ports_ != 64))
        throw std::invalid_argument("RTL timing requires 4 KiB with 64/96 entries and 2/4/8 segments, "
                                    "4 KiB with 72 entries and 4 segments, or 2 KiB with 96 entries and 4 segments, "
                                    "with exact bounds, "
                                    "fast single-frame allocation, and 64 pins");
    if (reuseEnabled_ && (!rtlTiming_ || !stream_ || !singlePageCommit_ ||
                          entries != 72 || maxSegments_ != 4 || pageBytes_ != pageBytes))
        throw std::invalid_argument("Slot reuse requires calibrated 72x4x4KiB stream+commit");
    leaseDirectory_.fill(-1);
    frames_ = capacity / pageBytes_;
    for (size_t frame = 0; frame < frames_; ++frame) usableFrames_.set(frame);
    for (size_t value = entries - 1; value; value >>= 1) ++slotBits_;
    slotMask_ = (1u << slotBits_) - 1;
    tailLength_ = encoding == "tail";
    objects_.resize(entries);
}

uint64_t LTCMPageManager::makeHandle(size_t directory, uint64_t generation) const
{
    return handleBit | (((generation << slotBits_) | directory) << offsetBits);
}

size_t LTCMPageManager::logicalBytes(const Object& object) const
{
    if (!tailLength_) return object.length;
    size_t pages = 0;
    for (unsigned i = 0; i < object.count; ++i) pages += object.runs[i].count;
    return pages * pageBytes_ - object.length;
}

void LTCMPageManager::setLength(Object& object, size_t bytes) const
{
    object.length = tailLength_ ? (pageBytes_ - bytes % pageBytes_) % pageBytes_ : bytes;
}

LTCMManager::ReserveResult LTCMPageManager::reserveDetailed(
    const std::vector<Request>& requests, size_t pageHeadroom, size_t directoryHeadroom,
    std::vector<uint64_t>& handles, uint64_t& grantCycle,
    const std::vector<Request>& progress, Progress mode, size_t minimumPages)
{
    const bool claimProgress = mode == Progress::Claim;
    handles.clear();
    grantCycle = cycle_;
    if (requests.empty()) return ReserveResult::Granted;
    if (!canReserve()) { ++allocationBackpressure_; return ReserveResult::Busy; }
    const auto slots = objects_.size();
    const auto requestCount = requests.size() + progress.size();
    if (rtlTiming_ && requestCount > 16)
        throw std::invalid_argument("LTCM RTL descriptor transaction exceeds 16 requests");
    const bool leaseBatch = std::any_of(requests.begin(), requests.end(),
                                       [](const Request& r) { return r.lease >= 0; });
    if (leaseBatch && (!reuseEnabled_ || mode != Progress::Check))
        return ReserveResult::Invalid;
    std::bitset<maxSlots> extending;
    for (const auto& request : requests) {
        if (!request.extendHandle) continue;
        const auto* existing = lookup(request.extendHandle);
        const auto directory = slot(request.extendHandle);
        if (reuseEnabled_ && existing && existing->lease >= 0) {
            grantCycle = cycle_ + 8;
            allocationAvailable_ = grantCycle + 1;
            return ReserveResult::Invalid;
        }
        if (!existing || (request.extendHandle & offsetMask) || existing->closing ||
                extending.test(directory) || mode != Progress::Check || request.use != Use::Output ||
                existing->use != Use::Output || logicalBytes(*existing) % pageBytes_ ||
                request.bytes % pageBytes_ || request.bytes > capacity - logicalBytes(*existing))
            throw std::invalid_argument("Invalid LTCM output extension");
        extending.set(directory);
    }
    const size_t newEntries = requests.size() - extending.count();
    if (requestCount > slots || (mode == Progress::Protect && (progressEntries_ || progress.empty())) ||
        (claimProgress && (!progressEntries_ || !progress.empty() || requests.size() != progressEntries_))) {
        throw std::invalid_argument("Invalid LTCM progress transaction");
    }
    const auto protectedEntries = claimProgress ? 0 : progressEntries_;
    if (claimProgress && borrowedFrames_) {
        if (rtlTiming_) {
            allocationAvailable_ = cycle_ + (split_ ? 3 : interval_);
            if (reuseEnabled_) grantCycle = allocationAvailable_ - 1;
        }
        ++capacityMisses_;
        return ReserveResult::Pages;
    }
    if (protectedEntries && requests.front().use != Use::DMA) {
        pageHeadroom = std::max<size_t>(1, pageHeadroom);
        directoryHeadroom = std::max<size_t>(1, directoryHeadroom);
    }
    pageHeadroom = std::min(pageHeadroom, capacity / pageBytes) * (pageBytes / pageBytes_);

    const auto usedSlots = std::count_if(objects_.begin(), objects_.end(),
        [](const Object& object) { return object.count != 0; });
    // Headroom prevents opportunistic objects from consuming the directory
    // entries required for already admitted work and DMA progress.
    const auto directoryNeed = usedSlots + newEntries + progress.size() + protectedEntries + directoryHeadroom;
    if (!leaseBatch && directoryNeed > slots) {
        if (rtlTiming_) allocationAvailable_ = cycle_ + (split_ ? 3 : interval_);
        if (usedSlots + newEntries > slots) directoryLimit_ = DirectoryLimit::Physical;
        else if (usedSlots + newEntries + progress.size() + protectedEntries > slots) directoryLimit_ = DirectoryLimit::Workspace;
        else directoryLimit_ = DirectoryLimit::Headroom;
        ++directoryMisses_;
        if (reuseEnabled_) grantCycle = allocationAvailable_ - 1;
        if (reuseEnabled_) {
            evictionPending_ = true;
            evictionStart_ = grantCycle;
        }
        return ReserveResult::Directory;
    }
    if (reuseEnabled_ && !leaseBatch && !claimProgress && minimumPages &&
        occupied_ + progressFrames_.count() - borrowedFrames_ + minimumPages + pageHeadroom > frames_) {
        grantCycle = cycle_ + 2;
        allocationAvailable_ = grantCycle + 1;
        evictionPending_ = true;
        evictionStart_ = grantCycle;
        ++capacityMisses_;
        return ReserveResult::Pages;
    }
    auto trial = claimProgress ? usableFrames_ & ~progressFrames_ : busy_ | progressFrames_;
    auto candidate = trial;
    auto loans = busy_ & progressFrames_;
    std::array<Object, maxSlots> grants{};
    std::array<unsigned, maxSlots> directories{};
    std::bitset<leaseEntries> seenLeases;
    std::bitset<maxSlots> hits;
    size_t hitCount = 0;
    unsigned next = 0;
    // Split header consumes three edges including the request handshake.
    uint64_t cost = split_ ? 2 : 0;
    auto reject = [&](ReserveResult result) {
        allocatorBusyCycles_ += std::max<uint64_t>(1, latency(cost));
        if (reuseEnabled_) grantCycle = cycle_ + latency(cost);
        allocationAvailable_ = cycle_ + (rtlTiming_ ? latency(cost) + 1 : std::max<uint64_t>(1, cost));
        return result;
    };

    std::bitset<maxSlots> mergedTails;
    for (size_t index = 0; index < requestCount; ++index) {
        if (rtlTiming_) cost += split_ ? 6 : 1; // Descriptor handshake and capacity check.
        const bool trialOnly = index >= requests.size();
        if (index == requests.size()) candidate = trial;
        const auto& request = trialOnly ? progress[index - requests.size()] : requests[index];
        if (request.lease >= 0) {
            if (!leaseBatch || trialOnly || size_t(request.lease) >= leaseEntries ||
                request.extendHandle || request.borrow || request.use == Use::DMA || request.use == Use::KV ||
                !request.bytes || request.bytes > capacity || !request.segments ||
                seenLeases.test(request.lease))
                return reject(ReserveResult::Invalid);
            seenLeases.set(request.lease);
            const auto directory = leaseDirectory_[request.lease];
            if (directory >= 0) {
                cost += 3 + 3 + 3; // REUSE_READ, REUSE_CHECK, REUSE_RECORD.
                const auto& object = objects_[directory];
                if (!object.closing || object.pins || object.retireAfter > cycle_ + cost - 6 ||
                    logicalBytes(object) != request.bytes || object.use != request.use ||
                    object.count > request.segments ||
                    object.generation == ((uint64_t{1} << (63-offsetBits-slotBits_))-1))
                    return reject(ReserveResult::Invalid);
                directories[index] = directory;
                hits.set(index);
                ++hitCount;
                continue;
            }
        }
        const auto* extended = !trialOnly && request.extendHandle ? lookup(request.extendHandle) : nullptr;
        if (!request.bytes || request.bytes > capacity || !request.segments ||
                (request.extendHandle && !extended) ||
                (request.borrow && (trialOnly || mode != Progress::Check || extended || !protectedEntries)))
            throw std::invalid_argument("Invalid LTCM allocation request");
        if (extended) {
            directories[index] = slot(request.extendHandle);
        } else {
            while (next < slots && objects_[next].count) ++next;
            if (next == slots) {
                directoryLimit_ = DirectoryLimit::Physical;
                ++directoryMisses_;
                return reject(ReserveResult::Directory);
            }
            directories[index] = next++;
        }
        const auto requestedFrames = (request.bytes + pageBytes_ - 1) / pageBytes_;
        unsigned pending = requestedFrames;
        if ((request.borrow && pending > progressFrames_.count() - loans.count()) ||
                trial.count() + (request.borrow ? 0 : pending) + (claimProgress ? 0 : pageHeadroom) > frames_) {
            ++capacityMisses_;
            const auto result = reject(ReserveResult::Pages);
            if (reuseEnabled_ && !leaseBatch && requestCount == 1) {
                evictionPending_ = true;
                evictionStart_ = grantCycle;
            }
            return result;
        }
        std::array<Run, 8> largest{};
        Run contiguous;
        const auto allocationMask = request.borrow ? loans | ~progressFrames_ : trial;
        const bool fast = fastSingleFrame_ && pending == 1;
        // Fast path uses a nonfull-word summary and a priority encoder within
        // the selected word. Both encoder stages and table writes are timed.
        if (rtlTiming_ || fast) cost += split_ ? (extended ? 7 : 3) : 1;
        else { cost += frames_ / 64; scans_ += frames_ / 64; }
        if (extended) {
            const auto tail = extended->runs[extended->count - 1];
            const auto first = tail.first + tail.count;
            const auto end = first + pending;
            if (!rtlTiming_) ++cost; // RTL handles the adjacent-tail check in PREPARE.
            if (end <= frames_) {
                unsigned frame = first;
                while (frame < end && !trial.test(frame)) ++frame;
                if (frame == end) {
                    contiguous = {first, pending};
                    mergedTails.set(index);
                }
            }
        }
        for (unsigned frame = 0; frame < frames_ && !contiguous.count;) {
            if (fast && !allocationMask.test(frame)) {
                contiguous = {frame, 1};
                cost += split_ ? 3 : 1;
                break;
            }
            if (allocationMask.test(frame)) { ++frame; continue; }
            const auto first = frame;
            do { ++frame; } while (frame < frames_ && !allocationMask.test(frame));
            const Run run{first, frame - first};
            cost += split_ ? 8 : 1;
            if (run.count >= pending) { contiguous = run; break; }
            auto place = std::find_if(largest.begin(), largest.end(),
                [&](const Run& current) { return run.count > current.count; });
            if (place != largest.end()) {
                std::move_backward(place, largest.end() - 1, largest.end());
                *place = run;
            }
        }
        auto& grant = grants[index];
        setLength(grant, request.bytes);
        grant.use = request.use;
        if (contiguous.count) largest[0] = contiguous;
        else {
            ++contiguousMisses_;
            if (rtlTiming_) cost += split_ ? 8 : 1; // Empty run ends the scan.
        }
        const auto limit = extended ? (mergedTails.test(index) ? 1 : maxSegments_ - extended->count)
                                     : std::min(request.segments, maxSegments_);
        for (unsigned i = 0; pending && i < limit && largest[i].count; ++i) {
            const auto count = std::min(pending, largest[i].count);
            grant.runs[grant.count++] = {largest[i].first, count};
            for (unsigned frame = largest[i].first; frame < largest[i].first + count; ++frame)
                (request.borrow ? loans : trial).set(frame);
            pending -= count;
            if (rtlTiming_) cost += split_ ? 4 : 1; // Apply one selected run to the trial bitmap.
        }
        if (pending) {
            ++segmentMisses_;
            if (rtlTiming_) cost += split_ ? 4 : 1; // PICK detects the exhausted segment budget.
            return reject(ReserveResult::Segments);
        }
        if (rtlTiming_) cost += split_ ? 3 : 1; // Stage the descriptor result.
        else if (!trialOnly) cost += grant.count + requestedFrames;
    }

    // The hardware has already selected the first free frame and slot when
    // validation completes. Account for the header and descriptor only.
    const auto& first = requests.front();
    if (leaseBatch) {
        cost += 3; // REUSE_LIMIT applies directory pressure to physical misses only.
        if (directoryNeed > slots + hitCount) {
            ++directoryMisses_;
            if (usedSlots + newEntries - hitCount > slots) directoryLimit_ = DirectoryLimit::Physical;
            else if (usedSlots + newEntries - hitCount + progress.size() + protectedEntries > slots)
                directoryLimit_ = DirectoryLimit::Workspace;
            else directoryLimit_ = DirectoryLimit::Headroom;
            return reject(ReserveResult::Directory);
        }
    }
    const bool single = !leaseBatch && requestCount == 1 && mode == Progress::Check &&
                        !first.extendHandle && !first.borrow && first.bytes <= pageBytes_;
    if (singlePageCommit_ && single) cost = 2 + 6;
    else if (rtlTiming_) cost += split_ ? 3 * requests.size() + 2 : requests.size() + 1;
    cost = latency(cost);
    if (single) {
        ++singleGrants_;
        if (first.use == Use::DMA) {
            ++singleDma_;
            singleDmaCycles_ += cost;
        }
    }
    grantCycle = cycle_ + cost;
    allocationAvailable_ = grantCycle + rtlTiming_;
    allocatorBusyCycles_ += cost;
    grantCycles_ += cost;
    maxGrantCycles_ = std::max(maxGrantCycles_, cost);
    for (size_t i = 0; i < requests.size(); ++i) {
        const auto directory = directories[i];
        auto& object = objects_[directory];
        const auto& request = requests[i];
        const auto extendHandle = request.extendHandle;
        if (hits.test(i)) {
            ++object.generation;
            object.visible = grantCycle;
            object.extensionVisible = 0;
            object.extensionOffset = capacity;
            object.closing = false;
            object.parked = false;
            ++leases_.hits;
            handles.push_back(makeHandle(directory, object.generation));
            continue;
        }
        if (extendHandle) {
            const auto& added = grants[i];
            const auto offset = logicalBytes(object);
            const bool wasMultiRun = object.count > 1;
            if (mergedTails.test(i)) {
                object.runs[object.count - 1].count += added.runs[0].count;
                for (auto& entry : cache_)
                    if (entry.handle == extendHandle) entry = {};
            } else {
                for (unsigned segment = 0; segment < added.count; ++segment)
                    object.runs[object.count++] = added.runs[segment];
            }
            setLength(object, offset + request.bytes);
            object.extensionVisible = grantCycle;
            object.extensionOffset = offset;
            handles.push_back(extendHandle + offset);
            liveBytes_ += request.bytes;
            roleFrames_[static_cast<size_t>(object.use)] += request.bytes / pageBytes_;
            multiRunObjects_ += !wasMultiRun && object.count > 1;
            if (trace_) for (unsigned segment = 0; segment < added.count; ++segment) {
                const auto run = added.runs[segment];
                trace_ << cycle_ << ",extend," << extendHandle << ',' << static_cast<unsigned>(object.use)
                       << ',' << run.first << ',' << run.count << ',' << request.bytes << ',' << grantCycle << '\n';
            }
            continue;
        }
        const auto generation = object.generation + 1;
        if (generation >= (uint64_t{1} << (63 - offsetBits - slotBits_)))
            throw std::overflow_error("LTCM generation exhausted");
        object = grants[i];
        object.generation = generation;
        object.visible = grantCycle;
        object.lease = request.lease;
        if (object.lease >= 0) {
            leaseDirectory_[object.lease] = static_cast<int>(directory);
            ++leases_.cold;
        }
        handles.push_back(makeHandle(directory, generation));
        liveBytes_ += request.bytes;
        roleFrames_[static_cast<size_t>(object.use)] += (request.bytes + pageBytes_ - 1) / pageBytes_;
        if (object.use == Use::DMA) ++liveDmaEntries_;
        ++allocations_;
        multiRunObjects_ += object.count > 1;
        if (trace_) for (unsigned segment = 0; segment < object.count; ++segment) {
            const auto run = object.runs[segment];
            trace_ << cycle_ << ",reserve," << handles.back() << ',' << static_cast<unsigned>(object.use)
                   << ',' << run.first << ',' << run.count << ',' << request.bytes << ',' << grantCycle << '\n';
        }
    }
    if (mode == Progress::Protect) {
        progressFrames_ = trial & ~candidate;
        progressEntries_ = progress.size();
        busy_ = candidate;
    } else if (claimProgress) {
        busy_ |= trial & progressFrames_;
        progressFrames_.reset();
        progressEntries_ = 0;
    } else {
        busy_ = ((progress.empty() ? trial : candidate) & ~progressFrames_) | loans;
    }
    borrowedFrames_ = loans.count();
    occupied_ = busy_.count();
    peak_ = std::max(peak_, occupied_);
    peakDirectoryEntries_ = std::max(peakDirectoryEntries_, usedSlots + newEntries - hitCount);
    return ReserveResult::Granted;
}

LTCMManager::Available LTCMPageManager::available() const
{
    const auto used = std::count_if(objects_.begin(), objects_.end(),
        [](const Object& object) { return object.count != 0; });
    const auto borrowable = progressFrames_.count() - borrowedFrames_;
    return {frames_ - occupied_ - borrowable,
            objects_.size() - used - progressEntries_, progressEntries_ != 0, borrowable};
}

bool LTCMPageManager::hasReclaimableObject() const
{
    return std::any_of(objects_.begin(), objects_.end(),
        [](const Object& object) { return object.closing && !object.pins && object.lease < 0; });
}

const LTCMPageManager::Object* LTCMPageManager::lookup(uint64_t handle) const
{
    const auto directory = slot(handle);
    if (!(handle & handleBit) || directory >= objects_.size()) return nullptr;
    const auto& object = objects_[directory];
    const auto generation = (handle & ~handleBit) >> (offsetBits + slotBits_);
    return object.count && generation == object.generation ? &object : nullptr;
}

LTCMPageManager::Object& LTCMPageManager::checked(uint64_t handle)
{
    if (!lookup(handle)) throw std::logic_error("Stale or unmapped LTCM handle");
    return objects_[slot(handle)];
}

bool LTCMPageManager::valid(uint64_t handle, size_t bytes) const
{
    const auto* object = lookup(handle);
    const auto offset = handle & offsetMask;
    if (!object || object->closing || !bytes) return false;
    const auto end = logicalBytes(*object);
    return offset < end && bytes <= end - offset;
}

bool LTCMPageManager::ready(uint64_t handle) const
{
    const auto* object = lookup(handle);
    return object && object->visible <= cycle_ && !object->closing &&
           ((handle & offsetMask) < object->extensionOffset || object->extensionVisible <= cycle_);
}

size_t LTCMPageManager::pin(uint64_t handle, size_t bytes, std::array<Span, 8>& spans,
                            uint64_t& readyCycle)
{
    if (!valid(handle, bytes)) throw std::logic_error("Invalid LTCM access");
    auto& object = checked(handle);
    const size_t offsetEnd = (handle & offsetMask) + bytes;
    // Exclusive first blocker per failed pin attempt. Check visibility and
    // credits first, then distinguish port contention from phase and walk.
    auto blocked = [&](uint64_t& reason) -> size_t {
        ++reason;
        ++translationBackpressure_;
        return 0;
    };
    if (object.visible > cycle_) return blocked(waitPublish_);
    if (offsetEnd > object.extensionOffset && object.extensionVisible > cycle_) return blocked(waitExtend_);
    if (inFlight_ >= ports_) return blocked(waitCredit_);
    if (rtlTiming_ && lastIssue_ == cycle_) return blocked(waitPort_);
    if (!issueEdge()) return blocked(waitPhase_);
    if (rtlTiming_ && !stream_ && lookupAvailable_ >= cycle_ && lookupAvailable_ != 0)
        return blocked(waitWalker_);
    lastIssue_ = cycle_;
    size_t offset = handle & offsetMask;
    const uint64_t key = handle & ~offsetMask;
    size_t count = 0;
    uint64_t lookups = 0;
    while (bytes) {
        auto it = std::find_if(cache_.begin(), cache_.end(), [&](const CacheEntry& entry) {
            return entry.handle == key && offset >= entry.logical &&
                   offset - entry.logical < entry.span.bytes;
        });
        if (!split_ && it != cache_.end()) {
            ++cacheHits_;
            if (rtlTiming_) ++lookups;
        }
        else {
            size_t logical = 0;
            for (unsigned index = 0; index < object.count; ++index) {
                const auto run = object.runs[index];
                const auto length = run.count * pageBytes_;
                ++lookups;
                if (offset - logical < length) {
                    auto& entry = cache_[replace_++ % cache_.size()];
                    entry = {key, logical, {run.first * pageBytes_, length}};
                    it = cache_.begin() + (&entry - cache_.data());
                    break;
                }
                logical += length;
            }
        }
        if (it == cache_.end()) throw std::logic_error("Missing LTCM mapping");
        const auto skip = offset - it->logical;
        const auto length = std::min(bytes, it->span.bytes - skip);
        spans[count++] = {it->span.physical + skip, length};
        bytes -= length;
        offset += length;
    }
    if (stream_) {
        // Directory read, prefix, clip, span calculation and commit.
        // Lookup completion is independent of the next input handshake.
        lookupAvailable_ = cycle_ + 5;
    } else if (split_) {
        // First-span forwarding finishes with the bounds check. Otherwise
        // each probe of the captured segment vector uses one access interval.
        const auto probes = offsetEnd <= object.runs[0].count * pageBytes_ ? 0 : lookups;
        lookupAvailable_ = cycle_ + (1 + probes) * interval_ - 1;
    } else {
        lookupAvailable_ = std::max(cycle_, lookupAvailable_) + latency(std::max<uint64_t>(1, lookups));
    }
    // Do not expose a cache fill before the lookup queue reaches it.
    readyCycle = lookupAvailable_;
    ++translated_;
    ++object.pins;
    ++inFlight_;
    return count;
}

uint64_t LTCMPageManager::enqueue(uint64_t& port)
{
    // The legacy synchronous model has no staged completion ports.
    if (!stagedCompletion()) return cycle_ + 1;
    if (stream_) {
        port = std::max(port, cycle_) + 1;
        return port + 5; // Each completion port accepts one per cycle.
    }
    const auto phase = (cycle_ + interval_ - 1) % interval_;
    port = std::max(port, cycle_ + (interval_ - phase) % interval_) + interval_;
    return port; // First edge after the update becomes visible.
}

void LTCMPageManager::unpin(uint64_t handle)
{
    auto& object = checked(handle);
    if (!object.pins) throw std::logic_error("Unbalanced LTCM pin");
    const auto available = enqueue(unpinPort_);
    object.retireAfter = std::max(object.retireAfter, available);
    --object.pins;
    if (!stagedCompletion()) --inFlight_;
    else releaseAt_[releaseWrite_++ % ports_] = available;
    if (object.closing && !object.pins) {
        if (object.lease >= 0) nextLeasePark_ = std::min(nextLeasePark_, object.retireAfter);
        else nextSelection_ = std::min(nextSelection_, object.retireAfter);
    }
}

void LTCMPageManager::close(uint64_t handle)
{
    auto& object = checked(handle);
    if (object.closing || (handle & offsetMask)) throw std::logic_error("Duplicate LTCM close");
    object.retireAfter = std::max(object.retireAfter, enqueue(closePort_));
    if (!object.pins) {
        if (object.lease >= 0) nextLeasePark_ = std::min(nextLeasePark_, object.retireAfter);
        else nextSelection_ = std::min(nextSelection_, object.retireAfter);
    }
    object.closing = true;
    if (object.use == Use::DMA) --liveDmaEntries_;
    if (object.lease < 0) ++closes_;
}

bool LTCMPageManager::requestWorkspaceDrain()
{
    if (!reuseEnabled_ || !canReserve() || hasReclaimableObject()) return false;
    drainPending_ = true;
    evictionStart_ = cycle_ + 6;
    ++leases_.drains;
    return true;
}

void LTCMPageManager::expireLease(int directory)
{
    auto& object = objects_[directory];
    leaseDirectory_[object.lease] = -1;
    object.lease = -1;
    ++closes_;
    nextSelection_ = std::min(nextSelection_, cycle_ + 1);
}

void LTCMPageManager::serviceLeases()
{
    if (nextLeasePark_ <= cycle_) {
        nextLeasePark_ = UINT64_MAX;
        for (const auto directory : leaseDirectory_) {
            if (directory < 0) continue;
            auto& object = objects_[directory];
            if (object.parked || !object.closing || object.pins) continue;
            if (object.retireAfter > cycle_) nextLeasePark_ = std::min(nextLeasePark_, object.retireAfter);
            else {
                object.parked = true;
                ++leases_.parks;
            }
        }
    }
    if (!evictionPending_ && !drainPending_ && victim_ < 0) return;
    if (victim_ >= 0 && !objects_[victim_].count) {
        victim_ = -1;
        return; // The retiring owner becomes visible to the victim selector on the next edge.
    }
    if (victim_ >= 0 || cycle_ <= evictionStart_) return;
    bool closed = false, eligible = false;
    for (const auto directory : leaseDirectory_) {
        if (directory < 0) continue;
        const auto& object = objects_[directory];
        closed |= object.closing;
        eligible |= object.parked;
    }
    if (victimCandidate_ >= 0) {
        victim_ = victimCandidate_;
        if (evictionPending_) ++leases_.evictions;
        evictionPending_ = false;
        expireLease(victim_);
        victimCursor_ = 0;
        victimCandidate_ = indexedLease_ = -1;
    } else if (evictionPending_ && !eligible && noVictimsSampled_) {
        evictionPending_ = false;
        victimCursor_ = 0;
        indexedLease_ = -1;
    } else if (drainPending_ && !closed) {
        drainPending_ = false;
        victimCursor_ = 0;
        indexedLease_ = -1;
    } else {
        victimCandidate_ = indexedLease_ >= 0 && objects_[indexedLease_].parked ? indexedLease_ : -1;
        indexedLease_ = leaseDirectory_[victimCursor_];
        victimCursor_ = (victimCursor_+1) % leaseEntries;
    }
    noVictimsSampled_ = !eligible;
}

void LTCMPageManager::tick(uint64_t cycle)
{
    occupiedArea_ += (cycle - cycle_) * occupied_ * pageBytes_;
    borrowedArea_ += (cycle - cycle_) * borrowedFrames_ * pageBytes_;
    payloadArea_ += (cycle - cycle_) * liveBytes_;
    for (size_t i = 0; i < roleFrames_.size(); ++i)
        roleArea_[i] += (cycle - cycle_) * roleFrames_[i] * pageBytes_;
    cycle_ = cycle;
    reclaimedThisCycle_ = false;
    if (reuseEnabled_) serviceLeases();
    if (stagedCompletion()) {
        while (releaseRead_ != releaseWrite_ && releaseAt_[releaseRead_ % ports_] <= cycle_) {
            ++releaseRead_;
            --inFlight_;
        }
        if (!retiring_ && (split_ || issueEdge()) && cycle_ >= allocationAvailable_ &&
            cycle_ >= nextSelection_) {
            nextSelection_ = UINT64_MAX;
            for (size_t i = 0; i < objects_.size(); ++i) {
                auto& o = objects_[i];
                if (!o.closing || o.pins || o.lease >= 0) continue;
                if (o.retireAfter <= cycle_) {
                    retiringSlot_ = i;
                    retiring_ = true;
                    retireCycle_ = cycle_ + 7;
                    break;
                }
                nextSelection_ = std::min(nextSelection_, o.retireAfter);
            }
        }
        if (!retiring_ || cycle_ < retireCycle_) return;
    }
    if (rtlTiming_ && cycle_ < allocationAvailable_) return;
    for (size_t i = stagedCompletion() ? retiringSlot_ : 0; i < objects_.size(); ++i) {
        auto& object = objects_[i];
        if (!object.closing || object.pins || object.retireAfter > cycle_) continue;
        auto& run = object.runs[object.count - 1];
        const auto frame = run.first + --run.count;
        busy_.reset(frame);
        if (progressFrames_.test(frame)) --borrowedFrames_;
        if (trace_) {
            const auto directory = &object - objects_.data();
            const auto handle = makeHandle(directory, object.generation);
            trace_ << cycle_ << ",free," << handle << ',' << static_cast<unsigned>(object.use)
                   << ',' << frame << ",1,0," << cycle_ << '\n';
        }
        --occupied_;
        ++reclaimedFrames_;
        reclaimedThisCycle_ = true;
        --roleFrames_[static_cast<size_t>(object.use)];
        const size_t payload = tailLength_ ? pageBytes_ - object.length
                                           : (object.length - 1) % pageBytes_ + 1;
        object.length = tailLength_ ? 0 : object.length - payload;
        liveBytes_ -= payload;
        if (stagedCompletion()) {
            retiring_ = split_ && run.count != 0;
            if (retiring_) retireCycle_ = cycle_ + 2;
            else nextSelection_ = cycle_ + 1;
        }
        if (!run.count) --object.count;
        if (!object.count) object.closing = false;
        break;
    }
}

void LTCMPageManager::report(std::ostream& out, unsigned worker) const
{
    out << worker << ',' << cycle_ << ',' << occupied_ << ',' << peak_ << ','
        << occupiedArea_ << ',' << payloadArea_ << ',' << allocations_ << ',' << closes_
        << ',' << capacityMisses_ << ',' << directoryMisses_ << ',' << contiguousMisses_
        << ',' << segmentMisses_ << ',' << scans_ << ',' << translated_ << ','
        << cacheHits_ << ',' << translationBackpressure_
        << ',' << allocatorBusyCycles_ << ',' << allocationBackpressure_;
    for (auto area : roleArea_) out << ',' << area;
    out << ',' << grantCycles_ << ',' << maxGrantCycles_ << ',' << multiRunObjects_
        << ',' << peakDirectoryEntries_ << ',' << borrowedArea_
        << ',' << waitPublish_ << ',' << waitExtend_ << ',' << waitCredit_
        << ',' << waitPort_ << ',' << waitPhase_ << ',' << waitWalker_
        << ',' << singleGrants_ << ',' << singleDma_ << ',' << singleDmaCycles_;
    out << '\n';
}

void LTCMPageManager::enableTrace(const std::string& path)
{
    trace_.open(path);
    if (!trace_) throw std::runtime_error("Unable to open LTCM ownership trace");
    trace_ << "cycle,event,handle,use,physical_first_frame,frames,requested_bytes,grant_cycle\n";
}

void LTCMPageManager::directorySnapshot(std::ostream& out) const
{
    std::array<unsigned, 8> entriesByUse{};
    unsigned closing = 0, reclaimable = 0, pagesBeforeNextEntry = 0;
    for (const auto& object : objects_) {
        if (!object.count) continue;
        ++entriesByUse[static_cast<size_t>(object.use)];
        if (!object.closing) continue;
        ++closing;
        if (object.pins) continue;
        if (!reclaimable)
            for (unsigned index = 0; index < object.count; ++index)
                pagesBeforeNextEntry += object.runs[index].count;
        ++reclaimable;
    }
    out << occupied_ << ',' << closing << ',' << reclaimable << ',' << pagesBeforeNextEntry;
    for (auto count : entriesByUse) out << ',' << count;
    out << ',';
    const char* separator = "";
    for (size_t index = 0; index < objects_.size(); ++index) {
        const auto& object = objects_[index];
        if (!object.closing) continue;
        out << separator << makeHandle(index, object.generation);
        separator = "|";
    }
}

void LTCMPageManager::frameSnapshot(std::ostream& out) const
{
    for (const auto frames : roleFrames_) out << ',' << frames;
}

}
