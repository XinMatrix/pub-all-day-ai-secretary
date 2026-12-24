// Authenticated 20 ms Opus transport. Only a physical USB command can arm audio.
// Only the worker touches the codec, key material and jitter buffer.
#include "voice.h"
#include "esp_timer.h"
#include "esp_random.h"
#include "esp_heap_caps.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "mbedtls/gcm.h"
#include "mbedtls/platform_util.h"
#include "opus.h"
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

enum { BODY=60, HEAD=8, DEPTH=24, PRELOAD=8, MAX_PLC=3, BENCH=200, LIVE=1500 };
enum { UP=1, DOWN=2, CUT=3, HELLO=4, RESUME=5, KEEPALIVE=6, FINISH=7 };
enum { IDLE, AUTH, BUFFERING, PLAYING, MUTED, STOPPING };
typedef struct {
    uint8_t nonce[8], key[32], slots[DEPTH][BODY];
    OpusEncoder *enc;
    OpusDecoder *dec;
    mbedtls_gcm_context gcm;
    int16_t mic[SAMPLES], play[SAMPLES];
    unsigned first, size, missing, next, last_rx;
    unsigned rx, reject, bad, gap, plc, overflow, starts, cuts, sent, peak_us, late;
    unsigned decode_peak, input_peak, clipped, played, active_frames;
    bool live, muted, have_seq, playing, finish;
} stream_t;

static atomic_uint phase, tx_fail, q_full;
static atomic_bool cancel, cut;
static QueueHandle_t from_ble, to_ble;

bool voice_busy(void) { return atomic_load(&phase)!=IDLE; }
static bool accepting(void)
{
    unsigned s=atomic_load(&phase);
    return s!=IDLE && s!=STOPPING && !atomic_load(&cancel);
}
void voice_abort(void) { atomic_store(&cancel,true); }
void voice_cut(void) { atomic_store(&cut,true); }
void voice_tx_error(void) { atomic_fetch_add(&tx_fail,1); }
void voice_status(void)
{
    static const char *const names[]={"idle","auth","buffering","playing","muted","stopping"};
    printf("VOICE state=%s tx_fail=%u queue_full=%u\n",names[atomic_load(&phase)],
           atomic_load(&tx_fail),atomic_load(&q_full));
}
bool voice_in(const uint8_t *p)
{
    if (!accepting() || !from_ble) return false;
    if (xQueueSend(from_ble,p,0)==pdTRUE) return true;
    atomic_fetch_add(&q_full,1);
    return false;
}
bool voice_out(uint8_t *p)
{
    return accepting() && to_ble && xQueueReceive(to_ble,p,0)==pdTRUE;
}
static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time()/1000); }
static void wipe(void *p,size_t n) { mbedtls_platform_zeroize(p,n); }

static bool prepare(stream_t *s)
{
    mbedtls_gcm_init(&s->gcm);
    if (mbedtls_gcm_setkey(&s->gcm,MBEDTLS_CIPHER_ID_AES,s->key,256)) return false;
    s->enc=heap_caps_malloc(opus_encoder_get_size(1),MALLOC_CAP_8BIT|MALLOC_CAP_INTERNAL);
    s->dec=heap_caps_malloc(opus_decoder_get_size(1),MALLOC_CAP_8BIT|MALLOC_CAP_INTERNAL);
    if (!s->enc || !s->dec) return false;
    return opus_encoder_init(s->enc,SAMPLE_RATE,1,OPUS_APPLICATION_VOIP)==OPUS_OK &&
           opus_decoder_init(s->dec,SAMPLE_RATE,1)==OPUS_OK &&
           opus_encoder_ctl(s->enc,OPUS_SET_BITRATE(24000))==OPUS_OK &&
           opus_encoder_ctl(s->enc,OPUS_SET_VBR(0))==OPUS_OK &&
           opus_encoder_ctl(s->enc,OPUS_SET_DTX(0))==OPUS_OK &&
           opus_encoder_ctl(s->enc,OPUS_SET_COMPLEXITY(1))==OPUS_OK;
}

static void flush(stream_t *s,bool muted)
{
    s->first=s->size=s->missing=0;
    s->playing=false;
    s->muted=muted;
    wipe(s->slots,sizeof s->slots);
    wipe(s->play,sizeof s->play);
    opus_decoder_ctl(s->dec,OPUS_RESET_STATE);
    atomic_store(&phase,muted?MUTED:BUFFERING);
}

static void push(stream_t *s,const uint8_t *data)
{
    if (s->size>=DEPTH) {
        s->overflow++;
        flush(s,false);
    }
    unsigned i=(s->first+s->size++)%DEPTH;
    memcpy(s->slots[i],data,BODY);
}

static bool receive(stream_t *s,const uint8_t *p,bool handshake)
{
    uint8_t iv[12]={0}, body[BODY];
    unsigned seq=p[2]|((unsigned)p[3]<<8);
    memcpy(iv,s->nonce,8);
    memcpy(iv+8,p,4);
    if (p[0]!=3 || p[1]<DOWN || p[1]>FINISH ||
        mbedtls_gcm_auth_decrypt(&s->gcm,BODY,iv,sizeof iv,p,HEAD,p+HEAD+BODY,16,
                                  p+HEAD,body)) {
        ++s->bad;
        return false;
    }
    bool ok=false;
    if (handshake) {
        ok=p[1]==HELLO && seq==0;
    } else if (p[1]!=HELLO && seq>=s->next && seq<60000) {
        if (p[1]==FINISH) {
            s->finish=true;
        } else if (p[1]==KEEPALIVE) {
            // The control sequence advances without queuing audio.
        } else if (p[1]==CUT || p[1]==RESUME) {
            if (p[1]==CUT) ++s->cuts;
            flush(s,p[1]==CUT);
            s->have_seq=false;
        } else if (!s->muted) {
            if (opus_packet_get_nb_samples(body,BODY,SAMPLE_RATE)!=SAMPLES ||
                opus_packet_get_nb_channels(body)!=1) goto done;
            unsigned lost=s->have_seq ? seq-s->next : 0;
            s->gap+=lost;
            if (lost>MAX_PLC) flush(s,false);
            else while (lost--) {
                static const uint8_t empty[BODY]={0};
                push(s,empty);
            }
            push(s,body);
            s->have_seq=true;
            ++s->rx;
        }
        s->next=seq+1;
        ok=true;
    }
done:
    if (ok) s->last_rx=now_ms();
    else ++s->reject;
    wipe(body,sizeof body);
    return ok;
}

static bool encode(stream_t *s,unsigned seq)
{
    uint8_t p[VOICE_PACKET]={3,UP,(uint8_t)seq,(uint8_t)(seq>>8)}, iv[12]={0}, body[BODY];
    uint32_t stamp=now_ms();
    memcpy(p+4,&stamp,sizeof stamp);
    memcpy(iv,s->nonce,8);
    memcpy(iv+8,p,4);
    int n=opus_encode(s->enc,s->mic,SAMPLES,body,sizeof body);
    bool ok=n==BODY && !mbedtls_gcm_crypt_and_tag(&s->gcm,MBEDTLS_GCM_ENCRYPT,BODY,
        iv,sizeof iv,p,HEAD,body,p+HEAD,16,p+HEAD+BODY);
    wipe(body,sizeof body);
    if (!ok) return false;
    if (xQueueSend(to_ble,p,0)==pdTRUE) ++s->sent;
    else voice_tx_error();
    return true;
}

static void playout(stream_t *s)
{
    memset(s->play,0,sizeof s->play);
    if (s->muted) return;
    if (!s->playing) {
        if (s->size<PRELOAD) return;
        ++s->starts;
        s->playing=true;
        atomic_store(&phase,PLAYING);
    }
    uint8_t *data=NULL;
    if (s->size) {
        data=s->slots[s->first];
        s->first=(s->first+1)%DEPTH;
        --s->size;
        static const uint8_t empty[BODY]={0};
        if (!memcmp(data,empty,BODY)) data=NULL;
    } else if (s->have_seq) {
        ++s->next; // Do not play a tardy packet a second time after concealment.
    }
    if (!data) {
        if (++s->missing>MAX_PLC) {
            flush(s,false);
            s->have_seq=false;
            return;
        }
        ++s->plc;
    } else s->missing=0;
    int64_t begin=esp_timer_get_time();
    if (opus_decode(s->dec,data,data?BODY:0,s->play,SAMPLES,0)!=SAMPLES) {
        ++s->bad;
        flush(s,false);
    }
    else ++s->played;
    unsigned cost=(unsigned)(esp_timer_get_time()-begin);
    if (cost>s->decode_peak) s->decode_peak=cost;
    if (data) wipe(data,BODY);
}

static esp_err_t process(stream_t *s,bool *opened)
{
    uint8_t packet[VOICE_PACKET];
    if (!prepare(s)) return ESP_ERR_NO_MEM;
    uint32_t start=now_ms();
    for (;;) {
        if (atomic_load(&cancel) || !voice_link()) return ESP_ERR_INVALID_STATE;
        if (now_ms()-start>4000) return ESP_ERR_TIMEOUT;
        if (xQueueReceive(from_ble,packet,pdMS_TO_TICKS(50)) &&
            receive(s,packet,true)) break;
    }
    flush(s,false);
    if (s->live) {
        *opened=true;
        esp_err_t rc=audio_live_open();
        if (rc!=ESP_OK) return rc;
    }
    // Numerical input stays in RAM. Bench never opens the I2S device.
    uint32_t value=1;
    int64_t due=esp_timer_get_time();
    s->last_rx=now_ms();
    unsigned frames=s->live?LIVE:BENCH;
    for (unsigned seq=0;seq<frames;seq++) {
        if (atomic_load(&cancel) || !voice_link()) return ESP_ERR_INVALID_STATE;
        for (int i=0;i<DEPTH && xQueueReceive(from_ble,packet,0);i++)
            receive(s,packet,false);
        if (s->finish) return ESP_OK;
        if (atomic_exchange(&cut,false)) {
            ++s->cuts;
            flush(s,true);
        }
        if (now_ms()-s->last_rx>2000) return ESP_ERR_TIMEOUT;
        playout(s);
        if (s->live) {
            esp_err_t rc=audio_live_step(s->mic,s->play);
            if (rc!=ESP_OK) return rc;
            uint32_t energy=0;
            for (unsigned i=0;i<SAMPLES;i++) {
                int v=s->mic[i];
                unsigned a=(unsigned)(v<0?-v:v);
                if (a>s->input_peak) s->input_peak=a;
                if (a>=32760) ++s->clipped;
                energy+=a;
            }
            if (energy>128*SAMPLES) ++s->active_frames;
        } else {
            for (unsigned i=0;i<SAMPLES;i++) {
                value=1664525u*value+1013904223u;
                s->mic[i]=(int16_t)((int)(value>>20)-2048);
            }
        }
        int64_t before=esp_timer_get_time();
        if (!encode(s,seq)) return ESP_FAIL;
        unsigned cost=(unsigned)(esp_timer_get_time()-before);
        if (cost>s->peak_us) s->peak_us=cost;
        if (cost>=20000) ++s->late;
        if (!s->live) {
            due+=20000;
            while (esp_timer_get_time()<due) vTaskDelay(1);
        }
    }
    if (!s->live) {
        // Drain queued responses without feeding them into a live output.
        for (int i=0;i<40;i++) {
            if (atomic_load(&cancel) || !voice_link()) return ESP_ERR_INVALID_STATE;
            for (int j=0;j<DEPTH && xQueueReceive(from_ble,packet,0);j++) receive(s,packet,false);
            if (s->size) playout(s);
            vTaskDelay(pdMS_TO_TICKS(20));
        }
    }
    return ESP_OK;
}

static void worker(void *arg)
{
    stream_t *s=arg;
    bool opened=false;
    esp_err_t rc=process(s,&opened);
    atomic_store(&phase,STOPPING);
    esp_err_t down=opened?audio_live_close():ESP_OK;
    xQueueReset(from_ble);
    xQueueReset(to_ble);
    mbedtls_gcm_free(&s->gcm);
    if (s->enc) {wipe(s->enc,opus_encoder_get_size(1)); heap_caps_free(s->enc);}
    if (s->dec) {wipe(s->dec,opus_decoder_get_size(1)); heap_caps_free(s->dec);}
    printf("VOICE sent=%u rx=%u reject=%u bad=%u gap=%u plc=%u overflow=%u starts=%u "
           "cuts=%u tx_fail=%u full=%u enc_peak_us=%u enc_late=%u dec_peak_us=%u decoded=%u mic_peak=%u clip=%u active_frames=%u stack=%u\n",
           s->sent,s->rx,s->reject,s->bad,s->gap,s->plc,s->overflow,s->starts,
           s->cuts,atomic_load(&tx_fail),atomic_load(&q_full),s->peak_us,s->late,s->decode_peak,s->played,s->input_peak,s->clipped,s->active_frames,
           (unsigned)uxTaskGetStackHighWaterMark(NULL));
    wipe(s,sizeof *s);
    heap_caps_free(s);
    printf("END voice %s shutdown=%s\n",esp_err_to_name(rc),esp_err_to_name(down));
    atomic_store(&phase,IDLE);
    vTaskDelete(NULL);
}

static int digit(char c)
{
    if (c>='0' && c<='9') return c-'0';
    if (c>='a' && c<='f') return c-'a'+10;
    return -1;
}

esp_err_t voice_start(const char *hex,bool live)
{
    if (voice_busy() || !voice_link() || audio_busy() || network_on())
        return ESP_ERR_INVALID_STATE;
    if (strlen(hex)!=64) return ESP_ERR_INVALID_ARG;
    for (int i=0;i<64;i++) if (digit(hex[i])<0) return ESP_ERR_INVALID_ARG;
    if (!from_ble) from_ble=xQueueCreate(DEPTH,VOICE_PACKET);
    if (!to_ble) to_ble=xQueueCreate(8,VOICE_PACKET);
    if (!from_ble || !to_ble) return ESP_ERR_NO_MEM;
    xQueueReset(from_ble);
    xQueueReset(to_ble);
    stream_t *s=heap_caps_calloc(1,sizeof *s,MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT);
    if (!s) return ESP_ERR_NO_MEM;
    for (int i=0;i<32;i++) s->key[i]=digit(hex[2*i])*16+digit(hex[2*i+1]);
    s->live=live;
    esp_fill_random(s->nonce,sizeof s->nonce);
    printf("VOICE nonce=");
    for (int i=0;i<8;i++) printf("%02x",s->nonce[i]);
    puts("");
    atomic_store(&cut,false);
    atomic_store(&tx_fail,0);
    atomic_store(&q_full,0);
    atomic_store(&cancel,false);
    atomic_store(&phase,AUTH);
    if (xTaskCreatePinnedToCore(worker,"voice",49152,s,6,NULL,1)!=pdPASS) {
        atomic_store(&phase,IDLE);
        wipe(s,sizeof *s);
        heap_caps_free(s);
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}
