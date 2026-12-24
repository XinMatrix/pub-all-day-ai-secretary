// 16 kHz mono. High-pass + soft noise gate + bounded gain with per-frame peak guard.
#include "level.h"
#include "esp_timer.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

void level_init(Leveler *l)
{
    *l=(Leveler){.floor=60.0f,.gain=1.0f};
}

void level_process(Leveler *l,int16_t *x)
{
    float power=0,peak=1;
    for (int i=0;i<SAMPLES;i++) {
        float raw=x[i];
        l->hp=raw-l->previous+0.968f*l->hp;
        l->previous=raw;
        float y=fminf(32767.0f,fmaxf(-32767.0f,l->hp));
        power+=y*y;
        peak=fmaxf(peak,fabsf(y));
        x[i]=(int16_t)y;
    }
    float rms=sqrtf(power/SAMPLES+1);
    // Track low energy only. Freeze the estimate during likely speech.
    if (rms<l->floor*2.2f) {
        l->floor+=(rms-l->floor)*(rms<l->floor?0.12f:0.015f);
        l->floor=fmaxf(32.0f,fminf(l->floor,240.0f));
    }
    float open=fmaxf(145.0f,2.6f*l->floor);
    float target=fmaxf(0.25f,fminf(4.0f,3200.0f/rms));
    if (rms<open) {
        float ratio=rms/open;
        target=0.15f+0.85f*ratio*ratio;
        ++l->quiet;
    }
    float ceiling=26000.0f/peak;
    float g0=fminf(l->gain,ceiling);
    float g1=l->gain+(target-l->gain)*(target<l->gain?0.55f:0.12f);
    if (g1>ceiling || l->gain>ceiling) ++l->limited;
    g1=fminf(g1,ceiling);
    for (int i=0;i<SAMPLES;i++) x[i]=(int16_t)(x[i]*(g0+(g1-g0)*(i+1)/SAMPLES));
    l->gain=g1;
}

// Arithmetic fixtures, not microphone data. These samples never enter audio I/O.
esp_err_t level_check(void)
{
    Leveler l;
    level_init(&l);
    int16_t x[SAMPLES];
    unsigned worst=0,peak=0;
    uint32_t r=123;
    unsigned ratio[3]={0};
    for (int pass=0;pass<3;pass++) {
        const int amp[]={32,640,32767};
        for (int k=0;k<30;k++) {
            uint32_t before=0,after=0;
            for (int i=0;i<SAMPLES;i++) {
                r=1664525u*r+1013904223u;
                x[i]=(int16_t)((int)((r>>16)*amp[pass]/32768)-amp[pass]);
                before+=abs((int)x[i]);
            }
            int64_t a=esp_timer_get_time();
            level_process(&l,x);
            unsigned cost=(unsigned)(esp_timer_get_time()-a);
            if (cost>worst) worst=cost;
            for (int i=0;i<SAMPLES;i++) {
                unsigned mag=(unsigned)abs((int)x[i]);
                if (mag>peak) peak=mag;
                after+=mag;
            }
            ratio[pass]=(unsigned)((uint64_t)after*100/(before+1));
        }
    }
    printf("LEVEL noise_pct=%u soft_pct=%u loud_pct=%u peak=%u cpu_us=%u\n",
           ratio[0],ratio[1],ratio[2],peak,worst);
    return ratio[0]<50 && ratio[1]>150 && ratio[2]<100 && peak<=26000 &&
           worst<20000 ? ESP_OK : ESP_ERR_INVALID_RESPONSE;
}
