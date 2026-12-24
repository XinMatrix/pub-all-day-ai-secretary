// Authenticated 20 ms Opus transport. Only a physical USB command can arm audio.
// Only the worker touches the codec, key material and jitter buffer.
#include "voice.h"
#include "echo.h"
#include "level.h"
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
enum { UP=1, DOWN=2, CUT=3, HELLO=4, RESUME=5, KEEPALIVE=6, FINISH=7, ACK=9 };
enum { IDLE, AUTH, BUFFERING, PLAYING, MUTED, STOPPING, ARMED, RECORDING, HELD, SENDING };
enum { NOTE_LIMIT=15000 };
static unsigned lag=5, threshold=500, hold=4;
typedef struct {
    uint8_t nonce[8], key[32], slots[DEPTH][BODY];
    OpusEncoder *enc;
    OpusDecoder *dec;
    mbedtls_gcm_context gcm;
    int16_t mic[SAMPLES], play[SAMPLES];
    unsigned first, size, missing, next, last_rx;
    unsigned rx, reject, bad, gap, plc, overflow, starts, cuts, sent, peak_us, late;
    unsigned decode_peak, input_peak, clipped, played, active_frames;
    unsigned ack, attempts;
    uint32_t mask;
    bool terminal;
    Leveler level;
    Echo *echo;
    uint8_t *note;
    unsigned barge, dsp_peak;
    bool manual;
    bool live, muted, have_seq, playing, finish;
} stream_t;

static atomic_uint phase, tx_fail, q_full, backpressure;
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
    static const char *const names[]={"idle","auth","buffering","playing","muted","stopping","armed","recording","held","sending"};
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
    return accepting() && to_ble && xQueuePeek(to_ble,p,0)==pdTRUE;
}

bool voice_consumed(bool sent)
{
    // A stored note can wait for the next BLE event. Real-time frames cannot.
    if (!sent && atomic_load(&phase)==SENDING) {
        atomic_fetch_add(&backpressure,1);
        return false;
    }
    uint8_t frame[VOICE_PACKET];
    if (!sent) voice_tx_error();
    return xQueueReceive(to_ble,frame,0)==pdTRUE;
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
    if (p[0]!=3 || p[1]<DOWN || (p[1]>FINISH && p[1]!=ACK) ||
        mbedtls_gcm_auth_decrypt(&s->gcm,BODY,iv,sizeof iv,p,HEAD,p+HEAD+BODY,16,
                                  p+HEAD,body)) {
        ++s->bad;
        return false;
    }
    bool ok=false;
    if (handshake) {
        ok=p[1]==HELLO && seq==0;
    } else if (p[1]!=HELLO && seq>=s->next && seq<60000) {
        if (s->manual && p[1]!=KEEPALIVE && p[1]!=FINISH && p[1]!=ACK) goto done;
        if (p[1]==ACK) {
            if (!s->manual || atomic_load(&phase)!=SENDING || s->terminal) goto done;
            unsigned base=body[0]|((unsigned)body[1]<<8);
            uint32_t bits;
            memcpy(&bits,body+2,4);
            if (base<s->ack || base>s->sent || (bits&1u)) goto done;
            if (s->sent-base<32 && (bits>>(s->sent-base))) goto done;
            s->ack=base;
            s->mask=bits;
        } else if (p[1]==FINISH) {
            if (s->manual && (!s->terminal || (body[0]|((unsigned)body[1]<<8))!=s->sent))
                goto done;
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
    if (s->manual) {
        if (!s->note || seq>=NOTE_LIMIT) return false;
        memcpy(s->note+seq*VOICE_PACKET,p,VOICE_PACKET);
        return true;
    }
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

// Both a validated physical short press and the USB test command use this edge.
// An edge outside a local, already-authorized session cannot open the microphone.
static atomic_bool edge;
static atomic_uint last_press;
enum { HOLD_MS=900, DEBOUNCE_MS=35, WINDOW=32, MAX_RETRY=4 };
static atomic_uint held_at, recorded, confirmed, retries, total_sessions, failed_sessions;
static atomic_int last_code;
static atomic_bool user_cancel;
static atomic_uint outcome;
static const char *const result_name[]={"none","running","delivered","cancelled","failed"};

void voice_health(void)
{
    printf("HEALTH outcome=%s code=%s frames=%u ack=%u retry=%u sessions=%u failed=%u "
           "psram_max=%u internal_min=%u tx_fail=%u queue_full=%u busy_ticks=%u\n",
           result_name[atomic_load(&outcome)],esp_err_to_name(atomic_load(&last_code)),
           atomic_load(&recorded),atomic_load(&confirmed),atomic_load(&retries),
           atomic_load(&total_sessions),atomic_load(&failed_sessions),
           (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM),
           (unsigned)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT),
           atomic_load(&tx_fail),atomic_load(&q_full),atomic_load(&backpressure));
}

static bool can_press(void)
{
    unsigned state=atomic_load(&phase);
    return state==ARMED || state==RECORDING || state==HELD;
}

static void discard_note(void)
{
    atomic_store(&user_cancel,true);
    voice_abort();
}

esp_err_t voice_button(bool down)
{
    if (!can_press()) return ESP_ERR_INVALID_STATE;
    unsigned time=now_ms();
    if (down) {
        unsigned empty=0;
        return atomic_compare_exchange_strong(&held_at,&empty,time?time:1) ?
               ESP_OK:ESP_ERR_INVALID_STATE;
    }
    unsigned at=atomic_exchange(&held_at,0);
    if (!at || time-at<DEBOUNCE_MS) return ESP_ERR_INVALID_STATE;
    if (time-at>=HOLD_MS) {discard_note(); return ESP_OK;}
    return voice_press();
}

static void check_hold(void)
{
    unsigned at=atomic_load(&held_at);
    if (at && now_ms()-at>=HOLD_MS && atomic_compare_exchange_strong(&held_at,&at,0))
        discard_note();
}

esp_err_t voice_press(void)
{
    unsigned state=atomic_load(&phase);
    if (atomic_load(&held_at) || (state!=ARMED && state!=RECORDING && state!=HELD)) return ESP_ERR_INVALID_STATE;
    unsigned t=now_ms(),last=atomic_load(&last_press);
    if ((last && t-last<300) || atomic_exchange(&edge,true)) return ESP_ERR_INVALID_STATE;
    atomic_store(&last_press,t);
    return ESP_OK;
}

static bool note_alive(stream_t *s)
{
    check_hold();
    uint8_t p[VOICE_PACKET];
    for (int i=0;i<DEPTH && xQueueReceive(from_ble,p,0);i++)
        receive(s,p,false);
    return !atomic_load(&cancel) && voice_link() && now_ms()-s->last_rx<3000;
}

// A cumulative ACK and a 32-bit selective ACK mask describe one receive window.
// Retries resend identical ciphertext. Never re-encrypt under a used nonce.
static esp_err_t transfer(stream_t *s,unsigned frames)
{
    atomic_store(&phase,SENDING);
    ble_window(true);
    unsigned next=0,round=0,burst=2,mark=0;
    uint32_t began=now_ms(),progress=began,refresh=began;
    while (s->ack<frames) {
        if (!note_alive(s) || s->finish) return ESP_ERR_INVALID_STATE;
        uint32_t t=now_ms();
        if (t-began>330000) return ESP_ERR_TIMEOUT;
        if (t-refresh>=60000) {ble_window(true); refresh=t;}
        if (s->ack>mark) {
            mark=s->ack;
            progress=t;
            round=0;
            atomic_store(&confirmed,mark);
        }
        if (t-progress>=500) {
            if (++round>MAX_RETRY) return ESP_ERR_TIMEOUT;
            next=s->ack;
            progress=t;
            burst=1;
            atomic_fetch_add(&retries,1);
        }
        if (next<s->ack) next=s->ack;
        unsigned queued=0;
        while (next<frames && next<s->ack+WINDOW && queued<burst) {
            if ((s->mask>>(next-s->ack))&1u) {
                ++next;
                continue;
            }
            if (!xQueueSend(to_ble,s->note+next*VOICE_PACKET,0)) break;
            ++queued;
            ++next;
            ++s->attempts;
            if (next>s->sent) s->sent=next;
        }
        vTaskDelay(1);
    }
    atomic_store(&confirmed,frames);
    uint8_t end[VOICE_PACKET]={3,8,(uint8_t)frames,(uint8_t)(frames>>8)};
    uint8_t iv[12]={0},body[BODY]={0};
    memcpy(iv,s->nonce,8);
    memcpy(iv+8,end,4);
    if (mbedtls_gcm_crypt_and_tag(&s->gcm,MBEDTLS_GCM_ENCRYPT,BODY,iv,sizeof iv,
        end,HEAD,body,end+HEAD,16,end+HEAD+BODY)) return ESP_FAIL;
    s->terminal=true;
    for (unsigned n=0;n<=MAX_RETRY;n++) {
        if (n) atomic_fetch_add(&retries,1);
        if (!xQueueSend(to_ble,end,pdMS_TO_TICKS(100))) return ESP_FAIL;
        uint32_t t=now_ms();
        while (now_ms()-t<600) {
            if (!note_alive(s)) return ESP_ERR_INVALID_STATE;
            if (s->finish) return ESP_OK;
            vTaskDelay(1);
        }
    }
    return ESP_ERR_TIMEOUT;
}

static esp_err_t note_run(stream_t *s,bool *opened)
{
    // Ciphertext only in external PSRAM. No notification at all before commit.
    s->note=heap_caps_calloc(NOTE_LIMIT,VOICE_PACKET,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
    if (!s->note) return ESP_ERR_NO_MEM;
    atomic_store(&edge,false);
    atomic_store(&last_press,0);
    atomic_store(&phase,ARMED);
    uint32_t start=now_ms();
    while (!atomic_exchange(&edge,false)) {
        if (!note_alive(s) || now_ms()-start>45000 || s->finish) return ESP_ERR_TIMEOUT;
        vTaskDelay(1);
    }
    if (!note_alive(s) || s->finish) return ESP_ERR_INVALID_STATE;
    if (s->live) {
        *opened=true;
        esp_err_t rc=audio_note_open();
        if (rc!=ESP_OK) return rc;
    }
    ble_window(true);
    atomic_store(&phase,RECORDING);
    int64_t due=esp_timer_get_time();
    unsigned frames=0;
    for (;frames<NOTE_LIMIT;frames++) {
        if (!note_alive(s) || s->finish) return ESP_ERR_INVALID_STATE;
        if (frames && atomic_exchange(&edge,false)) break;
        if (s->live) {
            esp_err_t rc=audio_live_step(s->mic,s->play);
            if (rc!=ESP_OK) return rc;
        } else {
            // Deterministic data before and after three seconds of all-zero input.
            for (int i=0;i<SAMPLES;i++) s->mic[i]=
                frames>=25 && frames<175 ? 0 : (int16_t)((i*37+frames*13)%1024-512);
        }
        if (frames && frames%3000==0 && !atomic_load(&cancel)) ble_window(true);
        level_process(&s->level,s->mic);
        int64_t enc=esp_timer_get_time();
        if (!encode(s,frames)) return ESP_FAIL;
        unsigned cost=(unsigned)(esp_timer_get_time()-enc);
        if (cost>s->peak_us) s->peak_us=cost;
        if (cost>=20000) ++s->late;
        atomic_store(&recorded,frames+1);
        if (!s->live) {
            due+=20000;
            while (esp_timer_get_time()<due) vTaskDelay(1);
        }
    }
    if (*opened) {
        esp_err_t rc=audio_live_close();
        *opened=false;
        if (rc!=ESP_OK) return rc;
    }
    if (frames==NOTE_LIMIT) {
        // The time cap stops capture. It must never substitute for consent.
        atomic_store(&phase,HELD);
        start=now_ms();
        while (!atomic_exchange(&edge,false)) {
            if (!note_alive(s) || s->finish || now_ms()-start>30000) return ESP_ERR_TIMEOUT;
            vTaskDelay(1);
        }
    }
    if (!note_alive(s) || s->finish) return ESP_ERR_INVALID_STATE;
    return transfer(s,frames);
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
    if (s->manual) return note_run(s,opened);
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
            if (s->echo) {
                int64_t a=esp_timer_get_time();
                bool interrupt=echo_frame(s->echo,s->mic,s->play,s->playing && !s->muted);
                unsigned elapsed=(unsigned)(esp_timer_get_time()-a);
                if (elapsed>s->dsp_peak) s->dsp_peak=elapsed;
                if (interrupt) {
                    ++s->barge;
                    ++s->cuts;
                    flush(s,true);
                    puts("VOICE barge=1");
                }
            }
            uint32_t energy=0;
            for (unsigned i=0;i<SAMPLES;i++) {
                int v=s->mic[i];
                unsigned a=(unsigned)(v<0?-v:v);
                if (a>s->input_peak) s->input_peak=a;
                if (a>=32760) ++s->clipped;
                energy+=a;
            }
            if (energy>128*SAMPLES) ++s->active_frames;
            level_process(&s->level,s->mic);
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
    if (s->echo) {
        printf("ECHO interrupts=%u dsp_peak_us=%u\n",s->barge,s->dsp_peak);
        wipe(s->echo,sizeof *s->echo);
        heap_caps_free(s->echo);
    }
    if (s->manual) {
        bool dropped=atomic_load(&user_cancel);
        unsigned outcome_id=dropped?3:rc==ESP_OK && down==ESP_OK?2:4;
        atomic_store(&last_code,down!=ESP_OK?down:rc);
        atomic_store(&outcome,outcome_id);
        if (outcome_id==4) atomic_fetch_add(&failed_sessions,1);
        printf("NOTE outcome=%s recorded=%u ack=%u attempts=%u retry=%u quiet=%u limited=%u\n",
            result_name[outcome_id],atomic_load(&recorded),atomic_load(&confirmed),
            s->attempts,atomic_load(&retries),s->level.quiet,s->level.limited);
    }
    if (s->note) {
        wipe(s->note,NOTE_LIMIT*VOICE_PACKET);
        heap_caps_free(s->note);
    }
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

esp_err_t echo_config(unsigned delay,unsigned level,unsigned count)
{
    if (voice_busy() || delay>=HISTORY || level<64 || level>5000 || count<2 || count>20)
        return ESP_ERR_INVALID_ARG;
    lag=delay; threshold=level; hold=count;
    return ESP_OK;
}

esp_err_t voice_start(const char *hex,voice_mode_t mode)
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
    s->live=(mode==LIVE_IO || mode==INTERJECT || mode==NOTE);
    s->manual=(mode==DEMO || mode==NOTE);
    if (mode==INTERJECT) {
        s->echo=heap_caps_malloc(sizeof(Echo),MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT);
        if (!s->echo) {
            wipe(s,sizeof *s);
            heap_caps_free(s);
            return ESP_ERR_NO_MEM;
        }
        echo_init(s->echo,lag,threshold,hold);
    }
    esp_fill_random(s->nonce,sizeof s->nonce);
    printf("VOICE nonce=");
    for (int i=0;i<8;i++) printf("%02x",s->nonce[i]);
    puts("");
    atomic_store(&cut,false);
    atomic_store(&tx_fail,0);
    atomic_store(&backpressure,0);
    atomic_store(&q_full,0);
    atomic_store(&cancel,false);
    level_init(&s->level);
    if (s->manual) {
        atomic_store(&held_at,0);
        atomic_store(&user_cancel,false);
        atomic_store(&last_code,ESP_OK);
        atomic_store(&recorded,0);
        atomic_store(&confirmed,0);
        atomic_store(&retries,0);
        atomic_store(&outcome,1);
        atomic_fetch_add(&total_sessions,1);
    }
    atomic_store(&phase,AUTH);
    if (xTaskCreatePinnedToCore(worker,"voice",49152,s,6,NULL,1)!=pdPASS) {
        if (s->manual) {
            atomic_store(&last_code,ESP_ERR_NO_MEM);
            atomic_store(&outcome,4);
            atomic_fetch_add(&failed_sessions,1);
        }
        atomic_store(&phase,IDLE);
        heap_caps_free(s->echo);
        wipe(s,sizeof *s);
        heap_caps_free(s);
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}
