#pragma once
#include <cstdint>
#include <cstdlib>
#include <cstring>
#if defined(__x86_64__) && defined(__GNUC__)
#include <immintrin.h>
namespace SST::Golem {
// Host simulation acceleration across eight independent output dots.
__attribute__((target("avx2,f16c")))
inline void hostProjectionDots(const float* matrix,const float* input,float* dots,
                              uint32_t rows,uint32_t stride,uint32_t k){
 const __m256i offsets=_mm256_setr_epi32(0,stride,2*stride,3*stride,4*stride,5*stride,6*stride,7*stride);
 for(uint32_t row=0;row<rows;row+=8){
  __m256 sum=_mm256_setzero_ps();
  for(uint32_t col=0;col<k;++col){
   const __m256 x=_mm256_set1_ps(input[col]);
   const __m256 w=_mm256_i32gather_ps(matrix+row*stride+col,offsets,4);
   const __m256 product=_mm256_cvtph_ps(_mm256_cvtps_ph(_mm256_mul_ps(w,x),0));
   sum=_mm256_cvtph_ps(_mm256_cvtps_ph(_mm256_add_ps(sum,product),0));
  }
  _mm256_storeu_ps(dots+row,sum);
 }
}
__attribute__((target("avx2,no-fma")))
inline void hostProjectionTwoLane(const float* matrix, const float* input, float* output,
                                  uint32_t rows, uint32_t stride, uint32_t k,
                                  bool accumulate) {
    const __m256i offsets = _mm256_setr_epi32(
        0, stride, 2 * stride, 3 * stride, 4 * stride, 5 * stride, 6 * stride, 7 * stride);
    for (uint32_t row = 0; row < rows; row += 8) {
        __m256 even = accumulate ? _mm256_loadu_ps(output + row) : _mm256_setzero_ps();
        __m256 odd = _mm256_setzero_ps();
        const float* weights = matrix + row * stride;
        for (uint32_t col = 0; col < k; col += 2) {
            const __m256 a = _mm256_i32gather_ps(weights + col, offsets, 4);
            even = _mm256_add_ps(even, _mm256_mul_ps(a, _mm256_set1_ps(input[col])));
            if (col + 1 < k) {
                const __m256 b = _mm256_i32gather_ps(weights + col + 1, offsets, 4);
                odd = _mm256_add_ps(odd, _mm256_mul_ps(b, _mm256_set1_ps(input[col + 1])));
            }
        }
        _mm256_storeu_ps(output + row, _mm256_add_ps(even, odd));
    }
}
inline bool hostProjectionEnabled(){
 static const bool enabled=[](){const char* x=std::getenv("HYBRID_HOST_FP16_SIMD");return x && std::strcmp(x,"1")==0 && __builtin_cpu_supports("avx2") && __builtin_cpu_supports("f16c");}();
 return enabled;
}
}
#else
namespace SST::Golem {inline bool hostProjectionEnabled(){return false;}}
#endif
