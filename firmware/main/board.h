#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

// Candidate wiring for the Mind 2x8 header. Do not drive its onboard oscillator.
enum {
    PIN_SDA = 8, PIN_SCL = 9, PIN_BCK = 4, PIN_WS = 5,
    PIN_TO_DAC = 6, PIN_FROM_ADC = 7, CODEC_ADDRESS = 0x1a,
    SAMPLE_RATE = 16000, FRAME_MS = 20, SAMPLES = SAMPLE_RATE * FRAME_MS / 1000,
    RECORD_FRAMES = 3000 / FRAME_MS,
};
esp_err_t codec_probe(void);
esp_err_t codec_start(bool playback);
esp_err_t codec_output(bool enable);
esp_err_t codec_down(void);
esp_err_t audio_start(bool playback);
bool audio_busy(void);
void audio_stop(void);
esp_err_t led_test(int pin);
esp_err_t network_scan(void);
esp_err_t network_join(const char *params);
esp_err_t network_check(const char *params);
void network_off(void);
bool network_on(void);
esp_err_t ble_boot(void);
esp_err_t ble_window(bool on);
void ble_report(void);
