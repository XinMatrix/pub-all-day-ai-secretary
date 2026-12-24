// BLE transport exerciser. No audio samples, network settings or device controls
// are exposed over GATT. The NimBLE host event queue owns the entire run state.
#include "voice.h"
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include "esp_random.h"
#include "esp_timer.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "host/ble_hs.h"
#include "host/ble_uuid.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"

// 8080000x-1f3b-489a-99a4-80c612ad73b1, encoded little-endian.
#define ID(x) BLE_UUID128_INIT(0xb1,0x73,0xad,0x12,0xc6,0x80,0xa4,0x99, \
                               0x9a,0x48,0x3b,0x1f,x,0x00,0x80,0x80)
static const ble_uuid128_t service=ID(0), ctl=ID(1), up=ID(2), down=ID(3), speech=ID(4);
static uint16_t speech_handle;
static atomic_bool voice_ready;
enum { PACKET=68, MAX_FRAMES=3000, WINDOW_MS=180000 };
static uint16_t connection=BLE_HS_CONN_HANDLE_NONE, notify_handle;
static bool subscribed, synced, terminating, ready;
static struct ble_npl_callout timer;
static char name[9];
static atomic_uint deadline;
static atomic_int state; // 0 idle, 1 advertising, 2 connected
static struct {
    uint8_t id;
    uint16_t limit, tx, failed, received, invalid, gaps, next_rx, late;
    uint32_t due, end;
    bool active;
} run;

static uint32_t now(void) { return (uint32_t)(esp_timer_get_time()/1000); }
static bool enabled(void)
{
    unsigned until=atomic_load(&deadline);
    if (!until) return false;
    if ((int32_t)(until-now())>0) return true;
    atomic_compare_exchange_strong(&deadline,&until,0);
    return false;
}
static void le16(uint8_t *p,uint16_t v) { p[0]=(uint8_t)v; p[1]=(uint8_t)(v>>8); }
static uint16_t read16(const uint8_t *p) { return p[0]|((uint16_t)p[1]<<8); }
static uint8_t sample(uint8_t type, uint16_t seq, unsigned i)
{
    return (uint8_t)(type + run.id*7 + seq*13 + i*17);
}

static void emit(uint32_t time)
{
    uint8_t msg[PACKET]={0x80,run.id};
    uint16_t seq=run.tx+run.failed;
    le16(msg+2,seq);
    le16(msg+4,(uint16_t)time);
    le16(msg+6,(uint16_t)(time>>16));
    for (unsigned i=8;i<PACKET;i++) msg[i]=sample(msg[0],seq,i);
    struct os_mbuf *packet=ble_hs_mbuf_from_flat(msg,sizeof msg);
    // notify_custom consumes the mbuf, including on error.
    if (!packet || ble_gatts_notify_custom(connection,notify_handle,packet)!=0)
        ++run.failed;
    else ++run.tx;
}

static int control(uint16_t handle,uint16_t attr,struct ble_gatt_access_ctxt *ctx,void *arg)
{
    (void)attr; (void)arg;
    if (voice_busy() || handle!=connection || !enabled()) return BLE_ATT_ERR_UNLIKELY;
    if (ctx->op==BLE_GATT_ACCESS_OP_READ_CHR) {
        uint8_t reply[20]={1,run.id};
        const uint16_t fields[]={ble_att_mtu(handle),run.limit,run.tx,run.failed,
            run.received,run.invalid,run.gaps,run.late,run.active?1:0};
        for (unsigned i=0;i<9;i++) le16(reply+2+i*2,fields[i]);
        return os_mbuf_append(ctx->om,reply,sizeof reply)==0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
    }
    uint8_t b[4];
    if (OS_MBUF_PKTLEN(ctx->om)!=4 || os_mbuf_copydata(ctx->om,0,4,b)!=0)
        return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    if (b[0]==0 && b[1]==run.id) {run.active=false; return 0;}
    uint16_t n=read16(b+2);
    if (b[0]!=1 || !b[1] || b[1]==run.id || run.active || n<1 || n>MAX_FRAMES ||
        atomic_load(&voice_ready) || !subscribed || ble_att_mtu(handle)<PACKET+3)
        return BLE_ATT_ERR_UNLIKELY;
    uint32_t first=now()+100;
    memset(&run,0,sizeof run);
    run.id=b[1]; run.limit=n; run.active=true;
    run.due=first;
    run.end=first+n*FRAME_MS+2500;
    return 0;
}

static int receive(uint16_t handle,uint16_t attr,struct ble_gatt_access_ctxt *ctx,void *arg)
{
    (void)attr; (void)arg;
    if (handle!=connection || !enabled() || !run.active) return BLE_ATT_ERR_UNLIKELY;
    uint8_t b[PACKET];
    if (OS_MBUF_PKTLEN(ctx->om)!=PACKET || os_mbuf_copydata(ctx->om,0,PACKET,b)!=0)
        goto bad;
    uint16_t seq=read16(b+2);
    if (b[0]!=0x81 || b[1]!=run.id || seq>=run.limit || seq<run.next_rx) goto bad;
    for (unsigned i=8;i<PACKET;i++) if (b[i]!=sample(b[0],seq,i)) goto bad;
    run.gaps+=seq-run.next_rx;
    run.next_rx=seq+1;
    ++run.received;
    return 0;
bad:
    if (run.invalid<UINT16_MAX) ++run.invalid;
    return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
}

bool voice_link(void)
{
    return atomic_load(&voice_ready) && enabled();
}

static int speech_data(uint16_t handle,uint16_t attr,struct ble_gatt_access_ctxt *ctx,void *arg)
{
    (void)arg; (void)attr;
    uint8_t packet[VOICE_PACKET];
    if (handle!=connection || !voice_link() || ctx->op!=BLE_GATT_ACCESS_OP_WRITE_CHR ||
        OS_MBUF_PKTLEN(ctx->om)!=sizeof packet ||
        os_mbuf_copydata(ctx->om,0,sizeof packet,packet)) return BLE_ATT_ERR_UNLIKELY;
    return voice_in(packet)?0:BLE_ATT_ERR_UNLIKELY;
}

static const struct ble_gatt_svc_def services[]={
    {.type=BLE_GATT_SVC_TYPE_PRIMARY,.uuid=&service.u,
     .characteristics=(struct ble_gatt_chr_def[]){
        {.uuid=&ctl.u,.access_cb=control,.flags=BLE_GATT_CHR_F_READ|BLE_GATT_CHR_F_WRITE},
        {.uuid=&up.u,.access_cb=control,.val_handle=&notify_handle,.flags=BLE_GATT_CHR_F_NOTIFY},
        {.uuid=&down.u,.access_cb=receive,.flags=BLE_GATT_CHR_F_WRITE_NO_RSP},
        {.uuid=&speech.u,.access_cb=speech_data,.val_handle=&speech_handle,
         .flags=BLE_GATT_CHR_F_NOTIFY|BLE_GATT_CHR_F_WRITE_NO_RSP},
        {0}}},
    {0}
};

static void clear_connection(void)
{
    connection=BLE_HS_CONN_HANDLE_NONE;
    atomic_store(&voice_ready,false);
    voice_abort();
    subscribed=terminating=false;
    memset(&run,0,sizeof run);
    atomic_store(&state,0);
}

static int gap(struct ble_gap_event *event,void *arg)
{
    (void)arg;
    switch (event->type) {
    case BLE_GAP_EVENT_CONNECT:
        if (event->connect.status==0) {
            connection=event->connect.conn_handle;
            atomic_store(&state,2);
        } else clear_connection();
        break;
    case BLE_GAP_EVENT_DISCONNECT:
        clear_connection();
        break;
    case BLE_GAP_EVENT_ADV_COMPLETE:
        if (connection==BLE_HS_CONN_HANDLE_NONE) atomic_store(&state,0);
        break;
    case BLE_GAP_EVENT_SUBSCRIBE:
        if (event->subscribe.conn_handle==connection && event->subscribe.attr_handle==speech_handle) {
            bool ok=event->subscribe.cur_notify && !run.active &&
                    ble_att_mtu(connection)>=VOICE_MTU;
            atomic_store(&voice_ready,ok);
            if (!ok) voice_abort();
        }
        if (event->subscribe.conn_handle==connection && event->subscribe.attr_handle==notify_handle) {
            subscribed=event->subscribe.cur_notify;
            if (!subscribed) run.active=false;
        }
        break;
    default: break;
    }
    return 0;
}

static void advertise(void)
{
    struct ble_hs_adv_fields fields={0};
    fields.flags=BLE_HS_ADV_F_DISC_GEN|BLE_HS_ADV_F_BREDR_UNSUP;
    fields.uuids128=&service;
    fields.num_uuids128=1;
    fields.uuids128_is_complete=1;
    fields.name=(uint8_t *)name;
    fields.name_len=strlen(name);
    fields.name_is_complete=1;
    struct ble_gap_adv_params params={
        .conn_mode=BLE_GAP_CONN_MODE_UND,.disc_mode=BLE_GAP_DISC_MODE_GEN,
        .itvl_min=160,.itvl_max=192
    };
    int rc=ble_gap_adv_set_fields(&fields);
    if (!rc) rc=ble_gap_adv_start(BLE_OWN_ADDR_RANDOM,NULL,BLE_HS_FOREVER,&params,gap,NULL);
    if (!rc) atomic_store(&state,1);
    else if (rc!=BLE_HS_ENOMEM && rc!=BLE_HS_EBUSY && rc!=BLE_HS_EALREADY) {
        printf("BLE advertising failed rc=%d\n",rc);
        atomic_store(&deadline,0);
    }
}

static void tick(struct ble_npl_event *event)
{
    (void)event;
    uint32_t time=now();
    if (synced && !enabled()) {
        run.active=false;
        if (connection!=BLE_HS_CONN_HANDLE_NONE && !terminating) {
            terminating=ble_gap_terminate(connection,BLE_ERR_REM_USER_CONN_TERM)==0;
        } else if (ble_gap_adv_active() && ble_gap_adv_stop()==0) atomic_store(&state,0);
    } else if (synced && connection==BLE_HS_CONN_HANDLE_NONE) {
        // The controller can stop advertising before the CONNECT callback.
        // Only a GAP event or a successful local stop returns us to idle.
        if (atomic_load(&state)==0 && !ble_gap_adv_active()) advertise();
    } else if (synced && run.active) {
        if ((int32_t)(time-run.end)>=0) run.active=false;
        else if (run.tx+run.failed<run.limit && (int32_t)(time-run.due)>=0) {
            if (time-run.due>=FRAME_MS) ++run.late;
            emit(time);
            run.due+=FRAME_MS;
        }
    }
    if (synced && voice_link() && voice_busy()) {
        uint8_t bytes[VOICE_PACKET];
        for (int i=0;i<4 && voice_out(bytes);i++) {
            struct os_mbuf *p=ble_hs_mbuf_from_flat(bytes,sizeof bytes);
            bool sent=p && ble_gatts_notify_custom(connection,speech_handle,p)==0;
            if (!voice_consumed(sent)) break;
        }
    }
    unsigned ms=(run.active || voice_busy())?10:100;
    ble_npl_callout_reset(&timer,ble_npl_time_ms_to_ticks32(ms));
}

static void on_reset(int reason)
{
    printf("BLE host reset %d\n",reason);
    synced=false;
    clear_connection();
}

static void on_sync(void)
{
    ble_addr_t addr;
    if (ble_hs_id_gen_rnd(0,&addr) || ble_hs_id_set_rnd(addr.val)) {
        puts("BLE random address unavailable");
        return;
    }
    synced=true;
    ble_npl_callout_reset(&timer,1);
}

static void host(void *arg)
{
    (void)arg;
    nimble_port_run();
    nimble_port_freertos_deinit();
}

void ble_report(void)
{
    printf("BLE name=%s state=%d window=%d\n",name,atomic_load(&state),enabled());
}

esp_err_t ble_window(bool on)
{
    if (!ready) return ESP_ERR_INVALID_STATE;
    if (!on) voice_abort();
    atomic_store(&deadline,on?now()+WINDOW_MS:0);
    return ESP_OK;
}

esp_err_t ble_boot(void)
{
    snprintf(name,sizeof name,"XM80%04X",(unsigned)(esp_random() & 0xffff));
    esp_err_t e=nimble_port_init();
    if (e!=ESP_OK) return e;
    ble_hs_cfg.sync_cb=on_sync;
    ble_hs_cfg.reset_cb=on_reset;
    ble_svc_gap_init();
    ble_svc_gatt_init();
    if (ble_svc_gap_device_name_set(name) || ble_gatts_count_cfg(services) ||
        ble_gatts_add_svcs(services) ||
        ble_npl_callout_init(&timer,nimble_port_get_dflt_eventq(),tick,NULL))
        return ESP_FAIL;
    ready=true;
    ble_window(true);
    nimble_port_freertos_init(host);
    return ESP_OK;
}

bool ble_idle(void)
{
    return ready && !enabled() && atomic_load(&state)==0 && !voice_busy();
}
