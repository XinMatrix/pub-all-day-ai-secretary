#pragma once
#include "board.h"
typedef struct {
    float previous, hp, floor, gain;
    unsigned quiet, limited;
} Leveler;

void level_init(Leveler *l);
void level_process(Leveler *l,int16_t *samples);
esp_err_t level_check(void);
