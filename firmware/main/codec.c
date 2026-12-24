#include "board.h"
#include "driver/i2c_master.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <stdio.h>

static i2c_master_bus_handle_t bus;
static i2c_master_dev_handle_t dev;
#define TRY(expr) do { esp_err_t r_ = (expr); if (r_ != ESP_OK) return r_; } while (0)
static void delay(unsigned ms) { vTaskDelay(pdMS_TO_TICKS(ms) + 1); }

esp_err_t codec_probe(void)
{
    if (!bus) {
        i2c_master_bus_config_t cfg = {
            .i2c_port = I2C_NUM_0, .sda_io_num = PIN_SDA, .scl_io_num = PIN_SCL,
            .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7,
            .flags.enable_internal_pullup = false, // external 3.3 V pull-ups required
        };
        TRY(i2c_new_master_bus(&cfg, &bus));
    }
    TRY(i2c_master_probe(bus, CODEC_ADDRESS, 80));
    if (!dev) {
        i2c_device_config_t cfg = {
            .dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = CODEC_ADDRESS,
            .scl_speed_hz = 100000,
        };
        TRY(i2c_master_bus_add_device(bus, &cfg, &dev));
    }
    return ESP_OK;
}

// WM8960 control is write-only: 7 register bits followed by 9 data bits.
static esp_err_t wr(unsigned reg, unsigned value)
{
    if (!dev || reg > 55 || value > 511) return ESP_ERR_INVALID_ARG;
    uint8_t b[] = {(uint8_t)((reg << 1) | (value >> 8)), (uint8_t)value};
    esp_err_t e = i2c_master_transmit(dev, b, sizeof b, 80);
    if (e != ESP_OK) printf("codec R%u %s\n", reg, esp_err_to_name(e));
    return e;
}

esp_err_t codec_start(bool playback)
{
    TRY(wr(15, 0));
    delay(10);
    TRY(wr(5, 8));     // soft mute
    TRY(wr(28, 0x094)); // anti-pop bias and soft start
    TRY(wr(25, 0x1c0)); // VREF and fast VMID
    delay(350);
    TRY(wr(28, 0x008));
    TRY(wr(25, 0x0c0));
    // 24 MHz / 2 * (8 + 0x3126e9 / 2^24) / 4 / 2 = 12.288 MHz.
    TRY(wr(52, 0x038));
    TRY(wr(53, 0x031));
    TRY(wr(54, 0x026));
    TRY(wr(55, 0x0e9));
    TRY(wr(26, 1));
    delay(250);
    TRY(wr(4, 0x0dd)); // ADC/DAC /3, SYSCLK /2, PLL
    TRY(wr(8, 0x1cc)); // BCLK /24 = 512 kHz
    TRY(wr(9, 0x040)); // both converters use DACLRC
    TRY(wr(7, 0x042)); // codec master, Philips I2S 16 bits
    TRY(wr(27, 3));    // 16 kHz
    TRY(wr(0, 0x017)); // 0 dB left PGA
    TRY(wr(1, 0x180)); // latch, right input muted
    TRY(wr(32, 0x118)); // LINPUT1, +13 dB boost to left ADC
    TRY(wr(33, 0));
    TRY(wr(47, playback ? 0x02c : 0x020)); // left PGA + optional L/R mixers
    TRY(wr(25, 0x0ea)); // 50k VMID, VREF, left input + ADC, MICBIAS
    if (playback) {
        TRY(wr(34, 0x100));
        TRY(wr(37, 0x100));
        TRY(wr(2, 0x05b)); // -30 dB headphone gain
        TRY(wr(3, 0x15b));
        TRY(wr(26, 0x1e1)); // stereo DAC and headphones only, no speakers
    }
    return ESP_OK;
}

esp_err_t codec_output(bool enable)
{
    return wr(5, enable ? 0 : 8);
}

esp_err_t codec_down(void)
{
    // Even if one write fails, still try to cut the analog paths and reset.
    esp_err_t first = codec_output(false);
    delay(30);
    const uint16_t seq[][2] = {{2,0}, {3,0x100}, {28,0x094}, {47,0}, {26,0}, {25,0}, {15,0}};
    for (unsigned i=0; i<sizeof seq/sizeof seq[0]; ++i) {
        esp_err_t e = wr(seq[i][0], seq[i][1]);
        if (first == ESP_OK) first = e;
    }
    return first;
}
