#include <sst/elements/golem/hybrid/persistentPrefill.h>
#include <sst/elements/golem/hybrid/persistentDescriptor.h>
#include <cassert>
#include <set>
struct Manager {
    enum class Use { Activation, Weight, Output };
    struct Request {
        size_t bytes;
        Use use;
        unsigned segments=4;
        uint64_t extendHandle=0;
        bool borrow=false;
    };
};
using Pool = SST::Golem::Hybrid::PersistentPrefill<Manager>;
using U = Pool::Use;


int main() {
    using D = SST::Golem::Hybrid::PersistentDescriptor;
    D::Words old{}, next{};
    old[39]=17;
    next[39]=23;
    next[0]=100;
    next[28]=55;
    auto packet=D::encode(old,next);
    assert(packet.size()==40 && D::resume(old,packet)==next);
    auto bad=[&](const auto& data){
        try { D::resume(old,data); } catch(const std::invalid_argument&) { return true; }
        return false;
    };
    packet[0]^=1;
    assert(bad(packet));
    packet[0]^=1;
    packet.pop_back();
    assert(bad(packet));
    next.fill(789);
    assert(D::encode(old,next).empty());
    Pool pool;
    std::set<uint64_t> closed;
    const auto close = [&](uint64_t handle){ assert(closed.insert(handle).second); };
    pool.reset(Pool::Group::Attention, 0, close);
    Pool::Query q{0xa000, 64, 64, 4096, 2};
    Pool::Query other{0xb000, 64, 64, 4096, 2};
    Pool::Mask selected;
    pool.park({1,8192,U::Activation,q}, 1, 1, close);
    auto hit=pool.find({8192,U::Activation},q,selected);
    assert(hit<Pool::capacity);
    selected.set(hit);
    assert(pool.find({8192,U::Activation},q,selected)==Pool::capacity);
    selected.reset(); // aborted mixed reservation
    assert(pool.find({8192,U::Activation},q,selected)==hit);
    assert(pool.find({8192,U::Activation},other,selected)==Pool::capacity);
    assert(pool.find({8192,U::Activation},{},selected)==Pool::capacity);
    assert(pool.find({8191,U::Activation},q,selected)==Pool::capacity);
    assert(pool.find({8192,U::Activation,4,0,true},q,selected)==Pool::capacity);
    assert(pool.find({8192,U::Weight},q,selected)==Pool::capacity);
    pool.park({2,8192,U::Activation,other},1,3,close);
    assert(closed.count(1));
    assert(pool.take(pool.find({8192,U::Activation},other,selected),4)==2);
    assert(pool.stats.queries==1 && pool.stats.qBytes==8192);
    for(size_t i=0;i<17;++i)pool.park({10+i,8192,U::Output},4,5,close);
    assert(pool.count()==16 && closed.count(26));
    assert(pool.find({8192,U::Output,4,10},{},selected)==Pool::capacity);
    for(unsigned i=0;i<8;++i) {
        ++q[0];
        pool.park({50+i,8192,U::Activation,q},8,6,close);
    }
    assert(pool.count()==24);
    pool.reset(Pool::Group::Ffn,9,close);
    assert(!pool.count() && closed.size()==26);
    assert(pool.stats.closed+pool.stats.hits==pool.stats.puts);
    assert(pool.stats.usefulByteCycles<=pool.stats.idleByteCycles);
}
