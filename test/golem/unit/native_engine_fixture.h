#pragma once

#include <sst/core/component.h>
#include <sst/elements/golem/tileengine/tileEngine.h>
#include <sst/elements/golem/tileunit/tileUnitAPI.h>
#include <stdexcept>
#include <cstdio>
#include <map>
using namespace SST;
using namespace SST::Golem;
static void require(bool ok,const char* message){if(!ok)throw std::runtime_error(message);}
// Deterministic input transport fixtures. The production TE, TU, CU, buffer
// scheduling, partial-C handling and completion events remain under test.
class FixtureMemory : public GlobalMemoryAPI {
public:
 SST_ELI_REGISTER_SUBCOMPONENT(FixtureMemory,"llmnative","Memory",SST_ELI_ELEMENT_VERSION(1,0,0),"Input/output fixture",GlobalMemoryAPI)
 FixtureMemory(ComponentId_t id,Params& p):GlobalMemoryAPI(id,p){}
 std::map<uint64_t,uint8_t> bytes;
 void wr_to_globalmem(uint64_t a,size_t n,const std::vector<uint8_t>& d) override {require(d.size()>=n,"short write");for(size_t i=0;i<n;++i)bytes[a+i]=d[i];}
 void rd_from_globalmem(uint64_t a,size_t n,std::vector<uint8_t>& d) override {d.resize(n);for(size_t i=0;i<n;++i)d[i]=bytes[a+i];}
#ifndef TILEMC_REFERENCE
 bool localReadAsync(uint64_t a,size_t n,LocalMemoryClient,uint64_t t,LocalReadCallback cb) override {std::vector<uint8_t>d;rd_from_globalmem(a,n,d);cb(true,t,d);return true;}
 bool localWriteAsync(uint64_t a,const std::vector<uint8_t>& d,LocalMemoryClient,uint64_t t,LocalWriteCallback cb) override {wr_to_globalmem(a,d.size(),d);cb(true,t);return true;}
 size_t localMaxRequestBytes() const override{return 4096;}
#endif
 void wr_to_network(uint64_t,size_t,std::vector<uint8_t>&) override {throw std::runtime_error("unexpected network write");}
 void rd_to_network(uint64_t,size_t,uint64_t) override {throw std::runtime_error("unexpected network read");}
 void setBaseAddr(uint64_t) override{}
 uint64_t getBaseAddr() const override{return 0;}
 uint64_t getSize() const override{return 1048576;}
#ifdef TILEMC_REFERENCE
 void dma_write_to_host(uint64_t a,size_t n,const std::vector<uint8_t>&d,DmaCallback cb) override{wr_to_globalmem(a,n,d);cb(true);}
 void dma_read_from_host_to_globalmem(uint64_t a,size_t n,uint64_t b,DmaCallback cb) override{std::vector<uint8_t>d;rd_from_globalmem(a,n,d);wr_to_globalmem(b,n,d);cb(true);}
#else
 void dma_write_to_host(uint64_t a,size_t n,const std::vector<uint8_t>&d,DmaCallback cb,DmaRequestKind) override{wr_to_globalmem(a,n,d);cb(true);}
 void dma_write_from_globalmem_to_host(uint64_t a,uint64_t b,size_t n,DmaCallback cb,DmaRequestKind) override{std::vector<uint8_t>d;rd_from_globalmem(a,n,d);wr_to_globalmem(b,n,d);cb(true);}
 void dma_read_from_host_to_globalmem(uint64_t a,size_t n,uint64_t b,DmaCallback cb,DmaRequestKind,const DmaConsumerMetadata&) override{std::vector<uint8_t>d;rd_from_globalmem(a,n,d);wr_to_globalmem(b,n,d);cb(true);}
 void dma_update_consumer_progress(uint64_t,uint64_t,const DmaConsumerMetadata&) override{}
 uint64_t dma_write_to_host_async(uint64_t a,size_t n,const std::vector<uint8_t>&d) override{wr_to_globalmem(a,n,d);return 1;}
 bool dma_completion_done(uint64_t) const override{return true;}
 void dma_completion_retire(uint64_t) override{}
 bool controlNetworkAvailable() const override{return false;}
 bool sendControlMessage(uint32_t,const ControlTransportMessage&) override{return false;}
 void setControlMessageHandler(ControlMessageHandler) override{}
#endif
};
class FixtureScheduler : public RequestSchedulerAPI {
public:
 SST_ELI_REGISTER_SUBCOMPONENT(FixtureScheduler,"llmnative","Scheduler",SST_ELI_ELEMENT_VERSION(1,0,0),"Panel readiness fixture",RequestSchedulerAPI)
 FixtureScheduler(ComponentId_t id,Params&p):RequestSchedulerAPI(id,p){}
 GlobalMemoryAPI* gm=nullptr;uint64_t serial=0;
 void bindGlobalMemory(GlobalMemoryAPI* g) override{gm=g;}
 uint64_t submitWindowTransaction(const WcpWindowTransaction&t) override {
  require(gm!=nullptr,"unbound fixture");
  const uint32_t kw=std::max(t.kWindowTiles,1u),kt=std::max(t.totalKTileCount,kw);
  for(uint32_t i=0;i<t.kTiles;++i){
   const uint32_t offset=t.useIndependentMatVecTiles?(i/kw)*kt+i%kw:i;
   uint64_t a=t.matBaseAddr+offset*t.matStrideBytes,b=t.vecBaseAddr+offset*t.vecStrideBytes;
#ifdef TEST_PLACEMENT
   if(!t.matSourceAddrs.empty() && i<t.matSourceAddrs.size())a=t.matSourceAddrs[i];
   if(!t.vecSourceAddrs.empty() && i<t.vecSourceAddrs.size())b=t.vecSourceAddrs[i];
#endif
   std::vector<uint8_t>d;
   if(!t.skipMatRead && (!t.useIndependentMatVecTiles || i<t.matTileCount)){
    gm->rd_from_globalmem(a,t.matStrideBytes,d);gm->wr_to_globalmem(t.localMatBaseAddr+(i%t.slotCount)*t.localMatSlotStrideBytes,d.size(),d);
   }
   if(!t.skipVecRead && (!t.useIndependentMatVecTiles || i<t.vecTileCount)){
    gm->rd_from_globalmem(b,t.vecStrideBytes,d);gm->wr_to_globalmem(t.localVecBaseAddr+(i%t.slotCount)*t.localVecSlotStrideBytes,d.size(),d);
   }
  }
  return ++serial;
 }
 bool isTileReady(uint64_t,uint32_t) const override{return true;}
 bool getTileKStepReadiness(uint64_t,uint32_t,uint32_t,bool&a,bool&b) const override{a=b=true;return true;}
 bool getTileTimeline(uint64_t,uint32_t,WcpTileTimelineDebug&) const override{return true;}
 uint64_t getTimelineCycle() const override{return getCurrentSimTime("1GHz");}
 void retireTileReady(uint64_t,uint32_t) override{}
 bool isTransactionDone(uint64_t) const override{return true;}
 void retireTransaction(uint64_t) override{}
};
