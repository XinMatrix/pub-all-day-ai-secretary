#pragma once
#include "board.h"

enum { VOICE_PACKET=84, VOICE_MTU=87 };
bool voice_busy(void);
bool voice_link(void);
typedef enum { DRY, LIVE_IO, INTERJECT, NOTE, DEMO } voice_mode_t;
esp_err_t voice_start(const char *hex_key, voice_mode_t mode);
esp_err_t voice_press(void);
esp_err_t audio_note_open(void);
esp_err_t echo_config(unsigned delay,unsigned level,unsigned count);
void voice_abort(void);
void voice_cut(void);
void voice_status(void);
bool voice_in(const uint8_t *packet);
bool voice_out(uint8_t *packet);
void voice_tx_error(void);

esp_err_t audio_live_open(void);
esp_err_t audio_live_step(int16_t *mic, const int16_t *play);
esp_err_t audio_live_close(void);
bool ble_idle(void);
esp_err_t voice_button(bool down);
void voice_health(void);
bool voice_consumed(bool sent);
