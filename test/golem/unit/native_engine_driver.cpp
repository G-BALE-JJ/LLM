#include "native_engine_fixture.h"

class NativeEngineDriver : public Component {
public:
 SST_ELI_REGISTER_COMPONENT(NativeEngineDriver,"llmnative","Driver",SST_ELI_ELEMENT_VERSION(1,0,0),"Native TE packed/placement checks",COMPONENT_CATEGORY_UNCATEGORIZED)
 SST_ELI_DOCUMENT_PARAMS({"placed","Use explicit HBM panel mapping","0"},{"replicate","Replicate B panels","0"},{"functional","Check values","1"},{"instance","Independent fixture instance","0"})
 SST_ELI_DOCUMENT_SUBCOMPONENT_SLOTS({"array","Production TU","SST::Golem::ComputeArray"},{"engine","Production TE","SST::Golem::TileEngineAPI"},{"memory","Fixture memory","SST::Golem::GlobalMemoryAPI"},{"scheduler","Fixture scheduler","SST::Golem::RequestSchedulerAPI"})
 NativeEngineDriver(ComponentId_t id,Params&p):Component(id){
  instance=p.find<uint32_t>("instance",0);
  const int placementMode=p.find<int>("placed",0);placed=placementMode!=0;packedPlacement=placementMode==2;replicate=p.find<int>("replicate",0);functional=p.find<int>("functional",1);
  a=loadUserSubComponent<TileUnitAPI>("array",ComponentInfo::SHARE_NONE,getTimeConverter("1ns"),new Event::Handler2<NativeEngineDriver,&NativeEngineDriver::arrayDone>(this));
  te=loadUserSubComponent<TileEngineAPI>("engine",ComponentInfo::SHARE_NONE);
  gm=loadUserSubComponent<GlobalMemoryAPI>("memory",ComponentInfo::SHARE_NONE);
  sched=loadUserSubComponent<RequestSchedulerAPI>("scheduler",ComponentInfo::SHARE_NONE);
  require(a&&te&&gm&&sched,"native subcomponent load failed");sched->bindGlobalMemory(gm);
  te->bindResources(instance,nullptr,gm,a,sched,nullptr);
  registerClock("1GHz",new Clock::Handler2<NativeEngineDriver,&NativeEngineDriver::tick>(this));
  registerAsPrimaryComponent();primaryComponentDoNotEndSim();
 }
 void setup() override{if(packedPlacement)code=2;launch();}
 void launch(){
  complete=false;outputs=0;
  WorkerTaskListHeader h;h.worker_slot=0;h.scheduler_worker_slot=instance;h.task_count=1;h.active_worker_cores=1;h.total_groups=1;
  h.data_memory_node_count=placed?4:2;h.mem_node_size=1048576;h.m=placed?6:3;h.n=placed?4:2;h.k=34;
  h.block_m=3;h.block_n=2;h.block_k=17;h.hw_input_size=17;h.hw_output_size=3;h.elem_bytes=4;
  h.local_slot_count=8;h.local_mat_ping_gm_addr=4096;h.local_vec_ping_gm_addr=16384;
  h.local_mat_slot_stride_bytes=256;h.local_vec_slot_stride_bytes=256;
  h.off_gemm_mat_base=0;h.off_gemm_vec_base=65536;h.off_gemm_out_base=131072;
  h.b_reuse_m_tiles=placed?2:1;h.a_reuse_n_tiles=placed?2:1;
  const auto mode=static_cast<XTileMC::ComputeMode>(code);
  XTileMC::PrecisionSpecV02 spec{code,XTileMC::inputBits(mode),XTileMC::integerMode(mode)?0u:1u,32,1,{0,0,0}};
  h.vec_stride_bytes=placed&&!packedPlacement?68:XTileMC::packedRowBytes(17,mode);h.mat_stride_bytes=3*h.vec_stride_bytes;
  const uint32_t ones[]={1,1,0x3c00,0x3f80,0x3f800000,0x3f800000,0x38,0x3c};
  auto payload=[&](unsigned rows,uint32_t raw){
   const unsigned bits=placed&&!packedPlacement?32:XTileMC::inputBits(mode);
   const unsigned rowBytes=unsigned(h.vec_stride_bytes);
   std::vector<uint8_t>data(rows*rowBytes,0);
   for(unsigned row=0;row<rows;++row)for(unsigned k=0;k<17;++k){
    const unsigned bit=k*bits;
    for(unsigned b=0;b<bits;++b)if(raw&(1u<<b))data[row*rowBytes+(bit+b)/8]|=1u<<((bit+b)%8);
   }
   return data;
  };
#ifdef TEST_PLACEMENT
  WorkloadPlacement plan;plan.dataNodes={1+2*instance,2+2*instance};plan.taskNodes={1+2*instance};plan.aNodes={1+2*instance,2+2*instance};plan.bNodes={2+2*instance,1+2*instance};plan.replicateB=replicate;
#endif
  for(uint32_t tile=0;tile<(placed?2u:1u);++tile)for(uint32_t kt=0;kt<2;++kt){
   const float value=float((instance+1)*(tile+1));
   const uint32_t placedBits=packedPlacement?GolemFp16(value).bits:floatToBits(value);
   auto mat=payload(3,placed?placedBits:ones[code]);
   auto vec=payload(2,placed?placedBits:ones[code]);
   uint64_t ma=1048576+h.off_gemm_mat_base+kt*h.mat_stride_bytes;
   uint64_t va=1048576+h.off_gemm_vec_base+kt*2*h.vec_stride_bytes;
#ifdef TEST_PLACEMENT
   if(placed){ma=plan.aAddress(tile,kt,2,h.mem_node_size,h.off_gemm_mat_base,h.mat_stride_bytes);va=plan.bAddress(tile,kt,2,1+2*instance,h.mem_node_size,h.off_gemm_vec_base,2*h.vec_stride_bytes);}
#endif
   gm->wr_to_globalmem(ma,mat.size(),mat);gm->wr_to_globalmem(va,vec.size(),vec);
  }
  require(te->setWindowCallbacks([this,mode](uint64_t task,uint64_t,const std::vector<uint8_t>& tile){
   require(tile.size()==24,"TE output shape differs");
   if(functional)for(unsigned i=0;i<6;++i){uint32_t bits=0;std::memcpy(&bits,tile.data()+4*i,4);
    const float expected=placed?34.f*float((task/2)+1)*float((task%2)+1)*float((instance+1)*(instance+1)):34.f;
    const uint32_t golden=!placed&&XTileMC::integerMode(mode)?34:floatToBits(expected);
    if(bits!=golden)std::fprintf(stderr,"MISMATCH task=%llu element=%u actual=%08x expected=%08x\n",(unsigned long long)task,i,bits,golden);
    require(bits==golden,"TE numerical output differs");}
   ++outputs;return true;
  },[this](uint64_t,uint64_t,uint64_t){complete=true;}),"callbacks rejected");
  bool ok=false;
#ifdef TEST_PLACEMENT
  if(placed)ok=te->startPlacedWindow(h,plan,packedPlacement?&spec:nullptr);
  else
#endif
  ok=te->startPrecisionWindow(h,spec);
  require(ok,"native window rejected");
 }
 bool tick(Cycle_t cycle){
  require(cycle<100000,"native TE timed out");
  if(complete){
   require(outputs==(placed?4u:1u),"TE tile completion count differs");
   if(!placed&&++code<8)launch();
   else{std::printf("[NATIVE_CYCLES] cycles=%llu\n",(unsigned long long)cycle);std::printf("[PASS] native TE: packed=%d placed=%d replicate=%d functional=%d instance=%u\n",!placed,placed,replicate,functional,instance);primaryComponentOKToEndSim();return true;}
  }
  te->tick(cycle);return false;
 }
 void arrayDone(Event* e){auto*ae=dynamic_cast<ArrayEvent*>(e);require(ae!=nullptr,"bad TE array event");te->handleArrayDone(ae->getArrayID(),getCurrentSimTime("1GHz"));delete e;}
private:
 TileUnitAPI*a=nullptr;TileEngineAPI*te=nullptr;GlobalMemoryAPI*gm=nullptr;RequestSchedulerAPI*sched=nullptr;
 bool placed=false,packedPlacement=false,replicate=false,functional=true,complete=false;uint32_t instance=0,code=0,outputs=0;
};
