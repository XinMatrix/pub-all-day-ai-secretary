#include "voice.h"
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include "driver/i2s_std.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static atomic_bool busy, cancel;
static i2s_chan_handle_t tx, rx;
static bool tx_active, rx_active;
static int16_t in[2*SAMPLES], out[2*SAMPLES];
static atomic_uint overruns;

static bool overflow(i2s_chan_handle_t chan, i2s_event_data_t *ev, void *ctx)
{
    (void)chan; (void)ev; (void)ctx;
    atomic_fetch_add(&overruns, 1);
    return false;
}

#define TRY(expr) do { esp_err_t r_=(expr); if (r_!=ESP_OK) return r_; } while (0)

static esp_err_t open_i2s(void)
{
    i2s_chan_config_t channel = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_SLAVE);
    channel.dma_desc_num = 6;
    channel.dma_frame_num = SAMPLES;
    channel.auto_clear = true;
    TRY(i2s_new_channel(&channel, &tx, &rx));
    i2s_std_config_t conf = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk=I2S_GPIO_UNUSED, .bclk=PIN_BCK, .ws=PIN_WS,
            .dout=PIN_TO_DAC, .din=PIN_FROM_ADC
        }
    };
    TRY(i2s_channel_init_std_mode(tx, &conf));
    TRY(i2s_channel_init_std_mode(rx, &conf));
    i2s_event_callbacks_t cb = {.on_recv_q_ovf = overflow};
    TRY(i2s_channel_register_event_callback(rx, &cb, NULL));
    TRY(i2s_channel_enable(tx));
    tx_active = true;
    TRY(i2s_channel_enable(rx));
    rx_active = true;
    return ESP_OK;
}

static void close_i2s(void)
{
    if (rx_active) i2s_channel_disable(rx);
    if (tx_active) i2s_channel_disable(tx);
    if (rx) i2s_del_channel(rx);
    if (tx) i2s_del_channel(tx);
    tx = rx = NULL;
    tx_active = rx_active = false;
    memset(in,0,sizeof in);
    memset(out,0,sizeof out);
}

static esp_err_t exchange(void)
{
    size_t n=0;
    TRY(i2s_channel_read(rx, in, sizeof in, &n, 250));
    if (n != sizeof in) return ESP_ERR_INVALID_SIZE;
    TRY(i2s_channel_write(tx, out, sizeof out, &n, 250));
    return n == sizeof out ? ESP_OK : ESP_ERR_INVALID_SIZE;
}

// 20 ms frames. Replay only the previous, finite clip, never live feedback.
static esp_err_t run(int16_t *clip)
{
    TRY(codec_start(clip != NULL));
    if (atomic_load(&cancel)) return ESP_OK;
    TRY(open_i2s());
    for (int i=0;i<15;++i) {
        if (atomic_load(&cancel)) return ESP_OK;
        TRY(exchange());
    }
    for (int pass=0; pass<(clip ? 2 : 1); ++pass) {
        if (pass) TRY(codec_output(true));
        const char *name=pass ? "duplex" : "level";
        printf("BEGIN %s 3000ms\n", name);
        int64_t start=esp_timer_get_time();
        unsigned peak=0, clipped=0;
        uint64_t power=0;
        for (int frame=0;frame<RECORD_FRAMES;++frame) {
            if (atomic_load(&cancel)) return ESP_OK;
            if (pass) {
                for (int i=0;i<SAMPLES;++i) {
                    int16_t v=clip[frame*SAMPLES+i]/2;
                    out[2*i]=out[2*i+1]=v;
                }
            }
            TRY(exchange());
            for (int i=0;i<SAMPLES;++i) {
                int v=in[2*i]; // drop right mic
                if (!pass && clip) clip[frame*SAMPLES+i]=(int16_t)v;
                unsigned a=(unsigned)(v<0 ? -v : v);
                if (a>peak) peak=a;
                clipped+=a>=32760;
                power+=(uint64_t)(v*v);
            }
            if (frame%25==24) {
                printf("METER %s frames=%d peak=%u mean_square=%u clip=%u\n",
                       name,frame+1,peak,(unsigned)(power/(25*SAMPLES)),clipped);
                power=peak=clipped=0;
            }
        }
        int64_t dt=esp_timer_get_time()-start;
        printf("CLOCK %s samples=%d elapsed_us=%lld rx_overflow=%u\n",name,
               RECORD_FRAMES*SAMPLES,(long long)dt,atomic_load(&overruns));
        if (dt<2850000 || dt>3150000 || atomic_load(&overruns)) return ESP_ERR_INVALID_RESPONSE;
    }
    memset(out,0,sizeof out);
    for (int i=0; i<8 && !atomic_load(&cancel); ++i) TRY(exchange());
    return ESP_OK;
}

static void worker(void *arg)
{
    int16_t *clip=arg;
    atomic_store(&overruns,0);
    esp_err_t result=run(clip);
    esp_err_t down=codec_down();
    close_i2s();
    if (clip) {
        volatile int16_t *p=clip;
        for (int i=0;i<RECORD_FRAMES*SAMPLES;++i) p[i]=0;
        heap_caps_free(clip);
    }
    if (down!=ESP_OK) printf("WARN codec shutdown unconfirmed; unplug USB\n");
    printf("END audio %s shutdown=%s\n",atomic_load(&cancel) ? "stopped" : esp_err_to_name(result),
           esp_err_to_name(down));
    atomic_store(&busy,false);
    vTaskDelete(NULL);
}

bool audio_busy(void) { return atomic_load(&busy); }
void audio_stop(void) { atomic_store(&cancel,true); }

esp_err_t audio_start(bool playback)
{
    if (audio_busy()) return ESP_ERR_INVALID_STATE;
    TRY(codec_probe());
    void *clip=NULL;
    if (playback) {
        clip=heap_caps_calloc(RECORD_FRAMES*SAMPLES,sizeof(int16_t),MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
        if (!clip) return ESP_ERR_NO_MEM;
    }
    atomic_store(&cancel,false);
    atomic_store(&busy,true);
    if (xTaskCreate(worker,"audio",6144,clip,6,NULL)!=pdPASS) {
        heap_caps_free(clip);
        atomic_store(&busy,false);
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}

// Only the authenticated stream worker uses these while it owns the audio path.
esp_err_t audio_live_open(void)
{
    atomic_store(&overruns,0);
    TRY(codec_probe());
    TRY(codec_start(true));
    TRY(open_i2s());
    for (int i=0;i<15;i++) {
        if (!voice_link()) return ESP_ERR_INVALID_STATE;
        TRY(exchange());
    }
    return codec_output(true);
}

esp_err_t audio_live_step(int16_t *mic,const int16_t *play)
{
    for (int i=0;i<SAMPLES;i++) out[2*i]=out[2*i+1]=play[i]/4;
    TRY(exchange());
    if (atomic_load(&overruns)) return ESP_ERR_INVALID_RESPONSE;
    for (int i=0;i<SAMPLES;i++) mic[i]=in[2*i];
    return ESP_OK;
}

esp_err_t audio_live_close(void)
{
    esp_err_t rc=codec_down();
    close_i2s();
    return rc;
}

// Manual capture never enables the headphone path.
esp_err_t audio_note_open(void)
{
    atomic_store(&overruns,0);
    TRY(codec_probe());
    TRY(codec_start(false));
    TRY(open_i2s());
    for (int i=0;i<15;i++) {
        if (!voice_link()) return ESP_ERR_INVALID_STATE;
        TRY(exchange());
    }
    return ESP_OK;
}
