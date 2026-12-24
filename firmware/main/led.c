#include "board.h"
#include "driver/rmt_tx.h"
#include "driver/gpio.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

// Test one dim GRB pixel only on an explicitly selected, verified pin.
esp_err_t led_test(int pin)
{
    if (pin!=48 && pin!=38) return ESP_ERR_INVALID_ARG;
    rmt_channel_handle_t chan=NULL;
    rmt_encoder_handle_t enc=NULL;
    rmt_tx_channel_config_t c={
        .clk_src=RMT_CLK_SRC_DEFAULT,.gpio_num=pin,.mem_block_symbols=48,
        .resolution_hz=10000000,.trans_queue_depth=1
    };
    rmt_bytes_encoder_config_t b={
        .bit0={.duration0=4,.level0=1,.duration1=9,.level1=0},
        .bit1={.duration0=8,.level0=1,.duration1=5,.level1=0},
        .flags.msb_first=1
    };
    rmt_transmit_config_t t={.loop_count=0};
    const uint8_t colors[][3]={{0,6,0},{6,0,0},{0,0,6},{0,0,0}};
    esp_err_t e=rmt_new_tx_channel(&c,&chan);
    if (e==ESP_OK) e=rmt_new_bytes_encoder(&b,&enc);
    if (e==ESP_OK) e=rmt_enable(chan);
    if (e==ESP_OK) {
        for (unsigned i=0;i<4 && e==ESP_OK;++i) {
            e=rmt_transmit(chan,enc,colors[i],3,&t);
            if (e==ESP_OK) e=rmt_tx_wait_all_done(chan,100);
            vTaskDelay(pdMS_TO_TICKS(250));
        }
        rmt_disable(chan);
    }
    if (enc) rmt_del_encoder(enc);
    if (chan) rmt_del_channel(chan);
    gpio_reset_pin(pin);
    return e;
}
