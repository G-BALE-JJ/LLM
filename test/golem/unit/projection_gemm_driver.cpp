#include "native_engine_fixture.h"

#include <array>
#include <sst/elements/golem/tileunit/tileUnitArrayModel.h>

namespace {
constexpr uint32_t rowCount = 64, tuCount = 2, capacity = 128, hybridWidth = 64;
constexpr uint64_t bankBytes = 1 << 20;
constexpr uint64_t matrixOffset = 0, vectorOffset = 65536, outputOffset = 131072;
using Mode = XTileMC::ComputeMode;

class ObservedArray : public TileUnitArrayModel<float> {
public:
    SST_ELI_REGISTER_SUBCOMPONENT(ObservedArray, "gemmalign", "ObservedArray",
        SST_ELI_ELEMENT_VERSION(1,0,0), "Record native MV launch cycles for a test fixture",
        SST::Golem::TileUnitArrayModel<float>)

    ObservedArray(ComponentId_t id, Params& params, TimeConverter* tc, Event::HandlerBase* handler)
        : TileUnitArrayModel<float>(id, params, tc, handler) {}

    std::array<uint64_t, tuCount> launch{};
#ifdef TILEMC_REFERENCE
    void beginMV(uint32_t tu) override {
        launch.at(tu) = getCurrentSimTime("1GHz");
        TileUnitArrayModel<float>::beginMV(tu);
    }
#else
    void beginComputation(uint32_t tu) override {
        launch.at(tu) = getCurrentSimTime("1GHz");
        TileUnitArrayModel<float>::beginComputation(tu);
    }
    void beginComputationActiveBank(uint32_t tu, uint32_t bank, uint32_t k) override {
        launch.at(tu) = getCurrentSimTime("1GHz");
        TileUnitArrayModel<float>::beginComputationActiveBank(tu, bank, k);
    }
#endif
};

class Driver : public Component {
public:
    SST_ELI_REGISTER_COMPONENT(Driver, "gemmalign", "Driver", SST_ELI_ELEMENT_VERSION(1,0,0),
        "Compare TileMC FP16 descriptor and Hybrid Projection results", COMPONENT_CATEGORY_UNCATEGORIZED)
    SST_ELI_DOCUMENT_PARAMS(
        {"k", "First panel K", "64"},
        {"hybrid", "Use the Hybrid TE proxy", "0"},
        {"last_k", "Final panel K override", "0"})
    SST_ELI_DOCUMENT_SUBCOMPONENT_SLOTS(
        {"array", "Observed TU", "SST::Golem::TileUnitAPI"},
        {"engine", "Production TE", "SST::Golem::TileEngineAPI"},
        {"memory", "Fixture memory", "SST::Golem::GlobalMemoryAPI"},
        {"scheduler", "Fixture scheduler", "SST::Golem::RequestSchedulerAPI"})

    Driver(ComponentId_t id, Params& params) : Component(id) {
        const uint32_t k = params.find<uint32_t>("k", 64);
        const uint32_t last = params.find<uint32_t>("last_k", 0);
        ks = {k, last ? last : k};
        hybrid = params.find<int>("hybrid", 0) != 0;
        require(k && k <= capacity && ks[1] <= capacity, "invalid test K");
        require(!hybrid || (k <= hybridWidth && ks[1] <= hybridWidth), "invalid Hybrid test K");
        array = dynamic_cast<ObservedArray*>(loadUserSubComponent<TileUnitAPI>(
            "array", ComponentInfo::SHARE_NONE, getTimeConverter("1ns"),
            new Event::Handler2<Driver,&Driver::arrayDone>(this)));
        te = loadUserSubComponent<TileEngineAPI>("engine", ComponentInfo::SHARE_NONE);
        gm = loadUserSubComponent<GlobalMemoryAPI>("memory", ComponentInfo::SHARE_NONE);
        auto* scheduler = loadUserSubComponent<RequestSchedulerAPI>("scheduler", ComponentInfo::SHARE_NONE);
        require(array && te && gm && scheduler, "fixture subcomponent load failed");
        scheduler->bindGlobalMemory(gm);
#ifdef TILEMC_REFERENCE
        te->bindResources(0, nullptr, gm, array, scheduler);
#else
        te->bindResources(0, nullptr, gm, array, scheduler, nullptr);
#endif
        registerAsPrimaryComponent();
        primaryComponentDoNotEndSim();
        registerClock("1GHz", new Clock::Handler2<Driver,&Driver::tick>(this));
    }

    void setup() override {
        if (!hybrid && ks[0] == ks[1]) startNative();
        else if (!hybrid) launchRaw();
    }

private:
    uint16_t weight(uint32_t panel, uint32_t row, uint32_t i) const {
        constexpr std::array<float, 5> first{32768, 1.f/1024, -32768, 1.f/4096, 1};
        constexpr std::array<float, 3> second{32768, -1, -32768};
        if (ks[0] == 3 && ks[1] == 3 && row >= 60) {
            if (panel != 0 || i != (row == 60 ? 1u : 0u)) return 0;
            // Combine with TU 1 inputs to hit the exact midpoint, its two
            // sides, and the negative rounding case near FP16 underflow.
            return golem_float_to_fp16(row == 61 ? (1.f-1.f/1024)/4096 :
                                      row == 63 ? -1.f/4096 : 1.f/4096);
        }
        if (row == 0) {
            const auto value = panel == 0 ? (i < first.size() ? first[i] : 0.f)
                                          : (i < second.size() ? second[i] : 0.f);
            return golem_float_to_fp16(value);
        }
        if (i % 17 == 0) return 1; // Smallest positive FP16 subnormal.
        return golem_float_to_fp16(float(int((i*7 + row*5 + panel*11) % 67)-33)/64);
    }

    uint16_t input(uint32_t panel, uint32_t tu, uint32_t i) const {
        if (tu == 0) return 0x3c00;
        if (ks[0] == 3 && ks[1] == 3 && panel == 0 && i < 2)
            return golem_float_to_fp16(i ? 1.f/8192 : (1.f+1.f/1024)/8192);
        return golem_float_to_fp16(float(int((i*13 + panel*17) % 73)-36)/128);
    }

    void startNative() {
        WorkerTaskListHeader h{};
        h.worker_slot = 0;
#ifndef TILEMC_REFERENCE
        h.scheduler_worker_slot = 0;
#endif
        h.task_count = h.active_worker_cores = h.total_groups = 1;
        h.data_memory_node_count = 2;
        h.mem_node_size = bankBytes;
        h.m = h.block_m = h.hw_output_size = rowCount;
        h.n = h.block_n = tuCount;
        h.block_k = h.hw_input_size = ks[0];
        h.k = ks[0] + ks[1];
        h.elem_bytes = 4;
        h.local_slot_count = 8;
        h.local_mat_ping_gm_addr = 4096;
        h.local_vec_ping_gm_addr = 262144;
        h.local_mat_slot_stride_bytes = capacity*rowCount*sizeof(uint16_t);
        h.local_vec_slot_stride_bytes = 4096;
        h.off_gemm_mat_base = matrixOffset;
        h.off_gemm_vec_base = vectorOffset;
        h.off_gemm_out_base = outputOffset;
        h.b_reuse_m_tiles = h.a_reuse_n_tiles = 1;
        h.vec_stride_bytes = XTileMC::packedRowBytes(ks[0], Mode::Fp16);
        h.mat_stride_bytes = rowCount * h.vec_stride_bytes;
        for (uint32_t panel = 0; panel < ks.size(); ++panel) {
            const auto write = [&](uint64_t address, uint32_t rows, bool weights) {
                std::vector<uint8_t> packed(rows * h.vec_stride_bytes, 0xff);
                for (uint32_t row = 0; row < rows; ++row)
                    for (uint32_t i = 0; i < ks[panel]; ++i) {
                        uint16_t v = weights ? weight(panel, row, i) : input(panel, row, i);
                        std::memcpy(packed.data() + row*h.vec_stride_bytes + 2*i, &v, sizeof(v));
                    }
                gm->wr_to_globalmem(address, packed.size(), packed);
            };
            write(bankBytes + matrixOffset + panel*h.mat_stride_bytes, rowCount, true);
            write(bankBytes + vectorOffset + panel*tuCount*h.vec_stride_bytes, tuCount, false);
        }
#ifdef TILEMC_REFERENCE
        require(te->startWindow(h, &spec), "base native descriptor rejected");
#else
        require(te->startPrecisionWindow(h, spec), "LLM native descriptor rejected");
#endif
    }

    void launchRaw() {
        const uint32_t k = ks[panelsComplete];
        require(array->configurePrecision(spec, k), "raw TU precision rejected");
        for (uint32_t tu = 0; tu < tuCount; ++tu) {
#ifdef TILEMC_REFERENCE
            array->setOutputMode(tu, panelsComplete ? 1 : 0);
#else
            array->configureOutputMode(tu, panelsComplete ? 1 : 0);
#endif
            for (uint32_t row = 0; row < rowCount; ++row) {
                if (panelsComplete) array->setOutputBits(tu, row, saved.at(tu*rowCount+row));
                for (uint32_t i = 0; i < capacity; ++i)
                    array->setMatrixBits(tu, row*capacity+i, i < k ? weight(panelsComplete,row,i) : 0x7e00);
            }
            for (uint32_t i = 0; i < capacity; ++i)
                array->setVectorBits(tu, i, i < k ? input(panelsComplete,tu,i) : 0x7e00);
#ifdef TILEMC_REFERENCE
            array->beginMV(tu);
#else
            array->beginComputation(tu);
#endif
        }
    }

#ifndef TILEMC_REFERENCE
    enum class Phase { Matrix, Input, Launch, Drain, Restore, Waiting, Done };
    inline static const std::vector<uint32_t> ids{0,1};

    void hybridTick(uint64_t cycle) {
        if (phase == Phase::Waiting || phase == Phase::Done) return;
        const auto old = phase;
        phase = Phase::Waiting;
        const uint32_t k = ks[panelsComplete];
        using Traffic = AttentionClusterTrafficClass;
        const auto ack = [this](Phase next) {
            return [this, next](bool ok, uint64_t) { require(ok, "Hybrid transfer failed"); phase = next; };
        };
        switch (old) {
        case Phase::Matrix: {
            std::vector<double> values(rowCount*hybridWidth, golem_fp16_to_float(0x7e00));
            for (uint32_t row = 0; row < rowCount; ++row)
                for (uint32_t i = 0; i < k; ++i)
                    values[row*hybridWidth+i] = golem_fp16_to_float(weight(panelsComplete,row,i));
            require(te->programGemmMatrixGroupClassBankAsync(ids, 0, values, 2, Traffic::ProjectionWeights,
                         ++tag, cycle, ack(Phase::Input)), "Hybrid matrix command rejected");
            break;
        }
        case Phase::Input: {
            std::vector<double> values(tuCount*hybridWidth, golem_fp16_to_float(0x7e00));
            for (uint32_t tu = 0; tu < tuCount; ++tu)
                for (uint32_t i = 0; i < k; ++i)
                    values[tu*hybridWidth+i] = golem_fp16_to_float(input(panelsComplete,tu,i));
            require(te->programGemmInputScatterBankAsync(ids, 0, values, 2, Traffic::ProjectionInputScatter,
                         ++tag, cycle, ack(Phase::Launch)), "Hybrid input command rejected");
            break;
        }
        case Phase::Launch:
            completions = tuCount;
            require(te->launchGemmArrayGroupActiveBank(ids, 0, panelsComplete ? 1 : 0, k, cycle,
                [this](uint32_t, uint64_t) {
                    if (--completions == 0) phase = Phase::Drain;
                }), "Hybrid launch rejected");
            break;
        case Phase::Drain:
            require(te->readGemmOutputGroupClassAsync(ids, 4, Traffic::ProjectionOutput, ++tag, cycle,
                [this](bool ok, uint64_t, const std::vector<double>& values) {
                    require(ok && values.size() == saved.size(), "Hybrid C drain failed");
                    for (uint32_t i = 0; i < values.size(); ++i)
                        require(floatToBits(float(values[i])) == saved[i], "Hybrid C transfer changed FP32 bits");
                    ++panelsComplete;
                    phase = panelsComplete == ks.size() ? Phase::Done : Phase::Restore;
                }), "Hybrid C read rejected");
            break;
        case Phase::Restore: {
            for (uint32_t tu : ids) array->configureOutputMode(tu, 2);
            std::vector<double> values;
            for (uint32_t bits : saved) values.push_back(floatFromBits(bits));
            require(te->writeGemmOutputGroupClassAsync(ids, values, 4, Traffic::ProjectionOutput,
                         ++tag, cycle, ack(Phase::Matrix)), "Hybrid C restore rejected");
            break;
        }
        default:
            throw std::logic_error("invalid GEMM fixture phase");
        }
    }
#endif

    bool tick(Cycle_t cycle) {
        require(cycle < 10000, "fixture timed out");
        if (hybrid) {
#ifndef TILEMC_REFERENCE
            if (phase == Phase::Done) return finishFixture();
            hybridTick(cycle);
#endif
        } else if (ks[0] == ks[1]) {
            if (!te->isBusy() && panelsComplete == ks.size()) return finishFixture();
        } else if (advanceRaw) {
            advanceRaw = false;
            if (panelsComplete == ks.size()) return finishFixture();
            launchRaw();
        }
        te->tick(cycle);
        return false;
    }

    bool finishFixture() {
        require(panelsComplete == ks.size(), "missing GEMM panel completion");
        for (uint32_t i = 0; i < saved.size(); ++i)
            std::printf("[FINAL] index=%u bits=%08x fp16=%04x\n",
                        i, saved[i], golem_float_to_fp16(floatFromBits(saved[i])));
        primaryComponentOKToEndSim();
        return true;
    }

    void arrayDone(Event* event) {
#ifdef TILEMC_REFERENCE
        const auto tu = static_cast<TileUnitEvent*>(event)->getTileUnitID();
#else
        const auto tu = static_cast<ArrayEvent*>(event)->getArrayID();
#endif
        const auto now = getCurrentSimTime("1GHz");
        const uint32_t k = ks.at(panelsComplete);
        const uint32_t packets = (k + 1)/2;
        require(now - array->launch.at(tu) == packets + 4, "native TU completion cycles differ");
        for (uint32_t row = 0; row < rowCount; ++row) {
            uint32_t bits = 0;
#ifndef TILEMC_REFERENCE
            if (hybrid) bits = floatToBits(static_cast<std::vector<float>*>(array->getOutputVector(tu))->at(row));
            else
#endif
                bits = array->outputBits(tu, row);
            saved.at(tu*rowCount+row) = bits;
            std::printf("[MV] panel=%u tu=%u row=%u k=%u packets=%u cycles=%llu fp32=%08x\n",
                panelsComplete, tu, row, k, packets, (unsigned long long)(now-array->launch.at(tu)), bits);
        }
        if (hybrid || ks[0] == ks[1]) te->handleArrayDone(tu, now);
        if (!hybrid && ++nativeCompletions == tuCount) {
            nativeCompletions = 0;
            ++panelsComplete;
            advanceRaw = ks[0] != ks[1];
        }
        delete event;
    }

    ObservedArray* array = nullptr;
    TileEngineAPI* te = nullptr;
    GlobalMemoryAPI* gm = nullptr;
    const XTileMC::PrecisionSpecV02 spec{static_cast<uint32_t>(Mode::Fp16),16,1,32,1,{0,0,0}};
    std::array<uint32_t,2> ks{};
    std::array<uint32_t,tuCount*rowCount> saved{};
    uint32_t panelsComplete = 0, nativeCompletions = 0;
    bool hybrid = false, advanceRaw = false;
#ifndef TILEMC_REFERENCE
    Phase phase = Phase::Matrix;
    uint32_t completions = 0;
    uint64_t tag = 0;
#endif
};
}
