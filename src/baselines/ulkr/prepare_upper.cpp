#include "upper_storage.hpp"
#include <chrono>
#include <iomanip>
int main(int argc,char** argv) {
    if(argc!=4) throw std::invalid_argument("prepare-upper nodes edges output");
    auto g=khop::Graph::load(std::stoul(argv[1]), argv[2]);
    using Clock=std::chrono::steady_clock;
    auto began=Clock::now();
    ulkr::TwoHop upper(g,ulkr::degree_order(g),17,true);
    auto built=Clock::now();
    std::ofstream f(argv[3],std::ios::binary);
    ulkr::write_upper(f,upper);
    f.close();
    if(!f) throw std::runtime_error("could not close index output");
    auto saved=Clock::now();
    auto [bytes,allocated]=upper.bytes();
    std::cout<<std::setprecision(15)<<"{\"upper_build_s\":"<<std::chrono::duration<double>(built-began).count()
        <<",\"write_s\":"<<std::chrono::duration<double>(saved-built).count()
        <<",\"payload_bytes\":"<<bytes<<",\"allocated_bytes\":"<<allocated<<"}\n";
}
