// The Python driver inserts the production callback bodies into this fixture.
#include <sst/elements/golem/attention/reuseWindowGemm.h>
#include <array>
#include <cstdio>
#include <limits>

using namespace SST::Golem;
using Bytes = std::vector<uint8_t>;
using Values = std::vector<double>;
using Task = std::array<uint64_t,40>;

constexpr uint64_t aScratch = 0x10000, bScratch = 0x90000, cScratch = 0xa0000;

void require(bool valid,const char*) { assert(valid); }

struct PanelFixture {
    GlobalMemoryAPI gm;
    TileEngineAPI te;
    ReuseWindowGemm job{&gm,&te};
    struct {
        uint64_t decodePanelB=0, decodePanelOwner=0;
    } w;
    struct {
        uint64_t b=0,c=0,score=0,cohort=0;
    } storage;
    struct Allocator {
        uint64_t live=bScratch;
        unsigned closes=0;
        void close(uint64_t handle) {
            assert(live==handle);
            ++closes;
            live=0;
        }
    } allocator;
    uint64_t cycle=0;
    bool decodeGqaPanel=true;
    Bytes packedSource;

    void complete(const Task& t,uint32_t i) {
        /* release */
    }

    void borrow(const Task& t) {
        bool panelPv=true;
        /* admit */
        /* bind */
    }

    Values unpack(const Bytes& bytes,unsigned width) {
        assert(width==2 && !(bytes.size()%2));
        Values v;
        for(size_t i=0;i<bytes.size();i+=2)
            v.push_back(golem_fp16_to_float(uint16_t(bytes[i]) | (uint16_t(bytes[i+1])<<8)));
        return v;
    }

    void readWeight(uint32_t,const Task&,uint32_t,uint32_t,uint32_t,
                    std::function<void(const Bytes&)> done) {
        done(packedSource);
    }

    uint64_t offsetAddress(uint32_t,uint64_t address) { return address; }

    void localWrite(uint32_t,uint64_t address,const Bytes& bytes,std::function<void()> ack) {
        for(size_t offset=0;offset<bytes.size();offset+=gm.localMaxRequestBytes()) {
            const size_t size=std::min(bytes.size()-offset,gm.localMaxRequestBytes());
            const bool last=offset+size==bytes.size();
            auto done=[last,ack](bool ok,uint64_t){assert(ok);if(last)ack();};
            gm.localWriteAsync(address+offset,Bytes(bytes.begin()+offset,bytes.begin()+offset+size),
                               LocalMemoryClient::RoCC,0,done);
        }
    }

    void loadB(const Task& t,uint64_t address,uint64_t dst,std::function<void(bool)> cb) {
        uint32_t nt=address>>32,kt=uint32_t(address),i=0;
        const auto nr=std::min<uint64_t>(64,t[8]-nt*64),kr=std::min<uint64_t>(64,t[9]-kt*64);
        /* packing */
    }

    void loadA(const Task& t,uint32_t count,const Bytes& b,ReuseWindowGemm::Loaded cb) {
        /* a_layout */
    }

    static Bytes operand(uint32_t rows,uint32_t columns) {
        Bytes bytes;
        for(uint32_t row=0;row<rows;++row)
            for(uint32_t col=0;col<columns;++col) {
                const auto bits=golem_float_to_fp16((row%5+col%7+1)*0.03125f);
                bytes.push_back(bits&255);
                bytes.push_back(bits>>8);
            }
        return bytes;
    }

    void expectBytes(uint64_t addr,const Bytes& original,uint32_t rows,uint32_t columns,
                     uint32_t physicalRows) {
        for(uint32_t row=0;row<physicalRows;++row)
            for(uint32_t col=0;col<64;++col)
                for(uint32_t byte=0;byte<2;++byte) {
                    const auto index=2*(row*columns+col)+byte;
                    const auto expected=row<rows && col<columns ? original.at(index) : 0;
                    assert(gm.bytes.at(addr+2*(row*64+col)+byte)==expected);
                }
    }

    void runPhase(uint32_t valid,bool pv) {
        const uint32_t phase=pv?2:1, columns=pv?64:valid, width=pv?valid:64;
        Task t{};
        t[2]=1; t[3]=1; t[7]=4; t[8]=columns; t[9]=width; t[16]=phase; t[29]=17;
        if(pv)borrow(t);
        else storage.b=bScratch;
        assert(storage.b==allocator.live);
        packedSource=operand(columns,width);
        const auto a=operand(4,width);
        const auto aValues=unpack(a,2), bValues=unpack(packedSource,2);
        te.rowsAcked.clear();
        bool done=false;
        uint64_t ackDue=0, writes=0;
        for(size_t i=0;i<8192;++i)gm.bytes[bScratch+i]=0xbb;
        for(size_t i=0;i<512;++i)gm.bytes[aScratch+i]=0xcc;
        job.start(4,1,{0},aScratch,bScratch,cScratch,
            [&](uint32_t k,auto cb){assert(k==0);loadA(t,width,a,cb);},
            [](uint32_t n,uint32_t k){assert(n==0 && k==0);return uint64_t{0};},
            [&](uint32_t n,const Values& v){
                assert(n==0 && te.rowsAcked==std::vector<uint32_t>({1,3,0,2}));
                assert(allocator.live==bScratch && !allocator.closes && !ackDue);
                expectBytes(aScratch,a,4,width,4);
                expectBytes(bScratch,packedSource,columns,width,64);
                for(uint32_t row=0;row<4;++row)
                    for(uint32_t col=0;col<columns;++col) {
                        float expected=0;
                        for(uint32_t k=0;k<width;++k)expected+=float(aValues[row*width+k])*float(bValues[col*width+k]);
                        assert(v[row*64+col]==expected);
                    }
                ackDue=cycle+19;
            },
            [&](bool ok){
                assert(ok && ackDue && ackDue<=cycle && !done);
                complete(t,0);
                done=true;
            },{},{},false,[&](uint64_t src,uint64_t dest,auto callback){
                assert(dest==bScratch && !writes);
                ++writes;
                loadB(t,src,dest,callback);
            },{},{},0,false,{},false,{},ReuseWindowGemm::Semantics(phase),2,
            false,{},false,{},{},false,{},false,0,width);
        for(uint64_t n=0;n<10000 && !done;++n,++cycle) {
            assert(allocator.live==bScratch && !allocator.closes);
            assert(w.decodePanelB==(pv?bScratch:0));
            te.step(cycle);
            if(!gm.portWrites.empty() && cycle%11==0) {
                auto write=std::move(gm.portWrites.front());
                gm.portWrites.erase(gm.portWrites.begin());
                write();
            }
            if(ackDue==cycle && ackDue)job.resumeOutput();
            job.tick(cycle);
        }
        assert(done && gm.portWrites.empty() && writes==1);
        assert(allocator.closes==uint32_t(pv));
        assert(w.decodePanelB==(pv?0:bScratch));
        assert(w.decodePanelOwner==(pv?0:17));
        assert(allocator.live==(pv?0:bScratch));
    }
};

void checkCausalMask(uint32_t length,uint32_t valid) {
    const bool causal=true;
    const struct { uint32_t attentionKeyBegin; } worker{(length-1)/64*64};
    struct {
        uint32_t row;
        std::vector<float> laneValues;
    } context{length-1,std::vector<float>(64,1.0f)};
    unsigned masked=0;
    for(uint32_t lane=0;lane<64;++lane) {
        const auto col=lane;
        /* mask */
        if(lane<valid)assert(context.laneValues[lane]==1.0f);
        else assert(context.laneValues[lane]==-std::numeric_limits<float>::infinity());
    }
    assert(masked==64-valid);
}

int main() {
    for (uint32_t length : {63,64,65,767,768,769}) {
        const uint32_t valid=(length-1)%64+1;
        checkCausalMask(length,valid);
        PanelFixture panel;
        panel.runPhase(valid,false);
        panel.runPhase(valid,true);
        std::printf("length=%u valid=%u panel_tail_and_ack=PASS\n",length,valid);
    }
}
