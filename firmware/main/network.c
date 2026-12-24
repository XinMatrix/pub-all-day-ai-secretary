#include "board.h"
#include <string.h>
#include <stdio.h>
#include "esp_event.h"
#include "esp_wifi.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "lwip/sockets.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"

#define CHECK(expr) do { esp_err_t err_=(expr); if(err_!=ESP_OK) return err_; } while(0)
static EventGroupHandle_t events;
static bool started, configured;
static int64_t expires;
enum { GOT_IP=1, LOST=2 };

static void change(void *ctx, esp_event_base_t base, int32_t event, void *data)
{
    (void)ctx; (void)data;
    if (base==IP_EVENT && event==IP_EVENT_STA_GOT_IP) {
        xEventGroupClearBits(events, LOST);
        xEventGroupSetBits(events, GOT_IP);
    } else if (base==WIFI_EVENT && event==WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(events, GOT_IP);
        xEventGroupSetBits(events, LOST);
    }
}

static esp_err_t init(void)
{
    if (!configured) {
        if (events) return ESP_ERR_INVALID_STATE; // do not retry a partial init
        events=xEventGroupCreate();
        if (!events) return ESP_ERR_NO_MEM;
        CHECK(esp_netif_init());
        CHECK(esp_event_loop_create_default());
        if (!esp_netif_create_default_wifi_sta()) return ESP_FAIL;
        wifi_init_config_t cfg=WIFI_INIT_CONFIG_DEFAULT();
        cfg.nvs_enable=0;
        CHECK(esp_wifi_init(&cfg));
        CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
        CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
        CHECK(esp_event_handler_register(WIFI_EVENT,WIFI_EVENT_STA_DISCONNECTED,change,NULL));
        CHECK(esp_event_handler_register(IP_EVENT,IP_EVENT_STA_GOT_IP,change,NULL));
        configured=true;
    }
    if (started) return ESP_ERR_INVALID_STATE;
    CHECK(esp_wifi_start());
    started=true;
    expires=esp_timer_get_time()+120000000;
    return ESP_OK;
}

void network_off(void)
{
    if (!started) return;
    esp_wifi_disconnect();
    wifi_config_t blank={0};
    esp_wifi_set_config(WIFI_IF_STA,&blank);
    esp_wifi_stop();
    xEventGroupClearBits(events,GOT_IP|LOST);
    started=false;
}

bool network_on(void)
{
    if (started && (esp_timer_get_time()>=expires || (xEventGroupGetBits(events)&LOST))) {
        network_off();
        printf("WIFI session closed\n");
    }
    return started;
}

esp_err_t network_scan(void)
{
    CHECK(init());
    uint16_t count=0;
    esp_err_t e=esp_wifi_scan_start(NULL,true);
    if (e==ESP_OK) e=esp_wifi_scan_get_ap_num(&count);
    esp_wifi_clear_ap_list();
    network_off();
    if (e==ESP_OK) printf("SCAN count=%u\n",count);
    return e;
}

static int digit(char ch)
{
    if (ch>='0' && ch<='9') return ch-'0';
    if (ch>='a' && ch<='f') return ch-'a'+10;
    return -1;
}

static bool decode(uint8_t *dst, size_t cap, const char *s, size_t len)
{
    if (!len || len%2 || len/2>cap) return false;
    for (size_t i=0;i<len;i+=2) {
        int a=digit(s[i]), b=digit(s[i+1]);
        if (a<0 || b<0 || (a==0 && b==0)) return false;
        dst[i/2]=(uint8_t)(a*16+b);
    }
    return true;
}

esp_err_t network_join(const char *params)
{
    const char *sep=strchr(params,' ');
    if (!sep || strlen(sep+1)<16) return ESP_ERR_INVALID_ARG;
    wifi_config_t cfg={0};
    cfg.sta.threshold.authmode=WIFI_AUTH_WPA2_PSK;
    bool valid=decode(cfg.sta.ssid,sizeof cfg.sta.ssid,params,sep-params)
        && decode(cfg.sta.password,63,sep+1,strlen(sep+1));
    esp_err_t e=valid ? init() : ESP_ERR_INVALID_ARG;
    if (e==ESP_OK) {
        xEventGroupClearBits(events,GOT_IP|LOST);
        e=esp_wifi_set_config(WIFI_IF_STA,&cfg);
    }
    volatile uint8_t *p=(volatile uint8_t *)&cfg;
    for (size_t i=0;i<sizeof cfg;++i) p[i]=0;
    if (e==ESP_OK) e=esp_wifi_connect();
    if (e==ESP_OK) {
        EventBits_t b=xEventGroupWaitBits(events,GOT_IP|LOST,pdFALSE,pdFALSE,pdMS_TO_TICKS(15000));
        if (!(b&GOT_IP) || (b&LOST)) e=ESP_ERR_TIMEOUT;
    }
    if (e!=ESP_OK) network_off();
    return e;
}

// Outbound bench check only. No remote commands, credentials or voice on UDP.
esp_err_t network_check(const char *params)
{
    if (!network_on()) return ESP_ERR_INVALID_STATE;
    char addr[16], tag[33], extra;
    if (sscanf(params,"%15[0-9.] %32[0-9a-f]%c",addr,tag,&extra)!=2 || strlen(tag)!=32)
        return ESP_ERR_INVALID_ARG;
    struct sockaddr_in peer={.sin_family=AF_INET,.sin_port=htons(38880)};
    if (inet_pton(AF_INET,addr,&peer.sin_addr)!=1) return ESP_ERR_INVALID_ARG;
    uint32_t ip=ntohl(peer.sin_addr.s_addr);
    if (!((ip>>24)==10 || (ip>>20)==0xac1 || (ip>>16)==0xc0a8)) return ESP_ERR_INVALID_ARG;
    int fd=socket(AF_INET,SOCK_DGRAM,0);
    if (fd<0) return ESP_FAIL;
    struct timeval timeout={.tv_sec=2};
    esp_err_t result=ESP_FAIL;
    char response[40];
    if (setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout)==0 &&
        connect(fd,(struct sockaddr *)&peer,sizeof peer)==0 && send(fd,tag,32,0)==32) {
        result=(recv(fd,response,sizeof response,0)==32 && memcmp(response,tag,32)==0)
            ? ESP_OK : ESP_ERR_TIMEOUT;
    }
    close(fd);
    return result;
}
