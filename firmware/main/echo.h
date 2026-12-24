#pragma once
#include "board.h"

// Frame delay accounts for I2S DMA. FIR taps cover the residual path.
enum { HISTORY=10, TAPS=64 };
typedef struct {
    int16_t reference[HISTORY][SAMPLES];
    float weight[TAPS], window[2*TAPS];
    float floor, norm;
    unsigned cursor, pos, warm, consecutive, lag, threshold, hold, tail;
} Echo;

void echo_init(Echo *e,unsigned lag,unsigned threshold,unsigned hold);
bool echo_frame(Echo *e,int16_t *mic,const int16_t *play,bool playing);
esp_err_t echo_check(void);
