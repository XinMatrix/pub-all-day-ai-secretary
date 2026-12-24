#include "voice.h"
#include "echo.h"
#include "level.h"
#include "esp_sleep.h"
#include <stdio.h>
#include <string.h>
#include "driver/uart.h"
#include "esp_app_desc.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_psram.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static int64_t armed_until;

static void status(void)
{
    esp_chip_info_t chip;
    esp_chip_info(&chip);
    uint32_t flash=0;
    esp_err_t e=esp_flash_get_physical_size(NULL,&flash);
    printf("XM80 fw=%s chip=esp32s3 cores=%d flash=%lu flash_read=%s psram=%u free=%lu "
           "audio=%s wifi=%s reset=%d\n",esp_app_get_description()->version,chip.cores,
           (unsigned long)flash,esp_err_to_name(e),(unsigned)esp_psram_get_size(),
           (unsigned long)esp_get_free_heap_size(),(audio_busy() || voice_busy())?"busy":"idle",
           network_on()?"on":"off",esp_reset_reason());
}

static esp_err_t command(const char *s)
{
    if (!strcmp(s,"status")) {status(); return ESP_OK;}
    if (!strcmp(s,"ping")) {puts("PONG XM80"); return ESP_OK;}
    if (!strcmp(s,"wake")) {
        printf("WAKE timer=%d\n",esp_sleep_get_wakeup_cause()==ESP_SLEEP_WAKEUP_TIMER);
        return ESP_OK;
    }
    if (!strcmp(s,"voice status")) {voice_status(); return ESP_OK;}
    if (!strcmp(s,"health")) {voice_health(); return ESP_OK;}
    if (!strcmp(s,"key down")) return voice_button(true);
    if (!strcmp(s,"key up")) return voice_button(false);
    if (!strcmp(s,"key")) return voice_press();
    if (!strcmp(s,"cut")) { voice_cut(); return ESP_OK; }
    if (!strcmp(s,"ble status")) { ble_report(); return ESP_OK; }
    if (!strcmp(s,"ble on")) return ble_window(true);
    if (!strcmp(s,"ble off")) return ble_window(false);
    if (!strcmp(s,"help")) {
        puts("status ping ble on|off|status led 48|38 scan off stop probe level replay voice status cut wake nap 5 key [down|up] echo check level check health");
        puts("Verify electrical levels and headset first. probe arms one level/replay for 60s.");
        return ESP_OK;
    }
    if (!strcmp(s,"stop") || !strcmp(s,"off")) {
        armed_until=0;
        ble_window(false);
        voice_abort();
        audio_stop();
        network_off();
        return ESP_OK;
    }
    if (audio_busy() || voice_busy()) return ESP_ERR_INVALID_STATE;
    if (!strcmp(s,"nap 5")) {
        if (!ble_idle() || network_on() || armed_until>esp_timer_get_time())
            return ESP_ERR_INVALID_STATE;
        esp_err_t rc=esp_sleep_enable_timer_wakeup(5000000);
        if (rc!=ESP_OK) return rc;
        puts("SLEEP timer=5");
        uart_wait_tx_done(UART_NUM_0,pdMS_TO_TICKS(100));
        esp_deep_sleep_start();
    }
    if (!strcmp(s,"level check")) return level_check();
    if (!strcmp(s,"echo check")) return echo_check();
    if (!strncmp(s,"echo set ",9)) {
        unsigned delay,level,count;
        char tail;
        if (sscanf(s+9,"%3u %5u %3u%c",&delay,&level,&count,&tail)!=3) return ESP_ERR_INVALID_ARG;
        return echo_config(delay,level,count);
    }
    if (!strncmp(s,"voice bench ",12)) return voice_start(s+12,DRY);
    if (!strncmp(s,"voice demo ",11)) return voice_start(s+11,DEMO);
    if (!strncmp(s,"voice live ",11) || !strncmp(s,"voice auto ",11) || !strncmp(s,"voice note ",11)) {
        if (esp_timer_get_time()>=armed_until) return ESP_ERR_INVALID_STATE;
        armed_until=0;
        return voice_start(s+11,s[6]=='n'?NOTE:s[6]=='a'?INTERJECT:LIVE_IO);
    }
    if (!strcmp(s,"led 48") || !strcmp(s,"led 38")) return led_test(s[4]=='4'?48:38);
    if (!strcmp(s,"scan")) return network_scan();
    if (!strncmp(s,"join ",5)) return network_join(s+5);
    if (!strncmp(s,"check ",6)) return network_check(s+6);
    if (!strcmp(s,"probe")) {
        armed_until=0;
        esp_err_t e=codec_probe();
        if (e==ESP_OK) {
            armed_until=esp_timer_get_time()+60000000;
            puts("ACK 0x1a; address only. level or replay once within 60s.");
        }
        return e;
    }
    if (!strcmp(s,"level") || !strcmp(s,"replay")) {
        if (esp_timer_get_time()>=armed_until) return ESP_ERR_INVALID_STATE;
        armed_until=0;
        return audio_start(!strcmp(s,"replay"));
    }
    return ESP_ERR_INVALID_ARG;
}

void app_main(void)
{
    setvbuf(stdout,NULL,_IONBF,0);
    ESP_ERROR_CHECK(uart_driver_install(UART_NUM_0,1024,0,0,NULL,0));
    status();
    esp_err_t ble = ble_boot();
    if (ble != ESP_OK) printf("WARN BLE init %s\n", esp_err_to_name(ble));
    ble_report();
    puts("READY XM80 / help / audio and Wi-Fi off");
    char line[224]={0};
    size_t used=0;
    bool discard=false;
    int64_t last=0;
    for (;;) {
        uint8_t ch;
        network_on();
        int n=uart_read_bytes(UART_NUM_0,&ch,1,pdMS_TO_TICKS(100));
        if (used && esp_timer_get_time()-last>3000000) {
            memset(line,0,sizeof line);
            used=0; discard=true;
        }
        if (n!=1) continue;
        last=esp_timer_get_time();
        if (ch=='\r' || ch=='\n') {
            if (used || discard) {
                line[used]=0;
                esp_err_t e=discard ? ESP_ERR_INVALID_ARG : command(line);
                memset(line,0,sizeof line);
                printf("RESULT %s\n",esp_err_to_name(e));
            }
            discard=false;
            used=0;
        } else if (ch<32 || ch>126 || used>=sizeof line-1) {
            discard=true;
        } else if (!discard) line[used++]=(char)ch;
    }
}
