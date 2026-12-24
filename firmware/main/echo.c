#include "echo.h"
#include "esp_timer.h"
#include "esp_heap_caps.h"
#include <stdio.h>
#include <string.h>

void echo_init(Echo *e,unsigned lag,unsigned threshold,unsigned hold)
{
    memset(e,0,sizeof *e);
    e->lag=lag;
    e->threshold=threshold;
    e->hold=hold;
    e->floor=1600;
}

static int16_t sample(float v)
{
    return v>32767?32767:v< -32768?-32768:(int16_t)v;
}

// Single-reference normalized LMS, followed by a conservative energy gate.
// Caller supplies the actual mono output after digital gain, before DMA.
bool echo_frame(Echo *e,int16_t *mic,const int16_t *play,bool playing)
{
    int16_t *current=e->reference[e->cursor];
    for (int i=0;i<SAMPLES;i++) current[i]=play[i]/4;
    int16_t *ref=e->reference[(e->cursor+HISTORY-e->lag)%HISTORY];
    e->cursor=(e->cursor+1)%HISTORY;
    float far=0,near=0;
    for (int i=0;i<SAMPLES;i++) {
        far+=(float)ref[i]*ref[i];
        near+=(float)mic[i]*mic[i];
    }
    far/=SAMPLES;
    near/=SAMPLES;
    bool strong=far>400;
    // Freeze adaptation during likely near-end speech, clipping or silence.
    bool adapt=strong && near<far*2 && e->consecutive==0;
    float residual=0;
    for (int i=0;i<SAMPLES;i++) {
        e->pos=(e->pos+TAPS-1)%TAPS;
        float *x=&e->window[e->pos];
        float v=ref[i];
        e->norm+=v*v-x[0]*x[0];
        if (e->norm<0) e->norm=0;
        x[0]=x[TAPS]=v;
        float prediction=0;
        for (int j=0;j<TAPS;j++) prediction+=x[j]*e->weight[j];
        float err=(float)mic[i]-prediction;
        if (adapt && mic[i]>-32000 && mic[i]<32000) {
            float gain=0.32f*err/(e->norm+65536.0f);
            for (int j=0;j<TAPS;j++) e->weight[j]+=gain*x[j];
        }
        mic[i]=sample(err);
        residual+=err*err;
    }
    residual/=SAMPLES;
    if (strong) e->tail=10;
    else if (e->tail) --e->tail;
    if (!playing) {
        if (!e->tail && residual<e->floor*9) e->floor=0.98f*e->floor+0.02f*residual;
        e->consecutive=e->warm=0;
        return false;
    }
    if (e->warm<e->lag+5) {++e->warm; return false;}
    float limit=(float)e->threshold*e->threshold;
    if (residual>limit && residual>e->floor*12 && residual>far*0.08f)
        ++e->consecutive;
    else e->consecutive=0;
    if (e->consecutive<e->hold) return false;
    e->consecutive=0;
    return true;
}

typedef struct {
    Echo echo;
    int16_t mic[SAMPLES],play[SAMPLES];
    int16_t path[3*SAMPLES+13];
} Fixture;

// Deterministic integer vectors only. No codec, radio or I2S interaction.
esp_err_t echo_check(void)
{
    Fixture *f=heap_caps_calloc(1,sizeof *f,MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT);
    if (!f) return ESP_ERR_NO_MEM;
    echo_init(&f->echo,3,500,4);
    uint32_t rng=7,pos=0,peak=0;
    unsigned false_cuts=0,hit=0;
    uint64_t before=0,after=0;
    for (unsigned k=0;k<90;k++) {
        for (int i=0;i<SAMPLES;i++) {
            rng=rng*1664525u+1013904223u;
            f->play[i]=(int)(rng>>18)-8192;
            int v=f->path[pos]/2;
            f->path[pos]=f->play[i]/4;
            pos=(pos+1)%(3*SAMPLES+13);
            if (k>=80) {
                rng=rng*1664525u+1013904223u;
                v+=(int)(rng>>19)-4096;
            }
            f->mic[i]=v;
            if (k>=40 && k<80) before+=(uint64_t)(v*v);
        }
        int64_t start=esp_timer_get_time();
        bool onset=echo_frame(&f->echo,f->mic,f->play,true);
        unsigned cost=(unsigned)(esp_timer_get_time()-start);
        if (cost>peak) peak=cost;
        if (onset && k<80) ++false_cuts;
        if (onset && k>=80 && !hit) hit=k-79;
        if (k>=40 && k<80)
            for (int i=0;i<SAMPLES;i++) after+=(uint64_t)(f->mic[i]*f->mic[i]);
    }
    heap_caps_free(f);
    printf("ECHO input=%llu residual=%llu false=%u hit_frames=%u peak_us=%u\n",
        (unsigned long long)before,(unsigned long long)after,false_cuts,hit,(unsigned)peak);
    return before>0 && after*10<before && !false_cuts && hit==4 && peak<20000 ?
           ESP_OK : ESP_ERR_INVALID_RESPONSE;
}
