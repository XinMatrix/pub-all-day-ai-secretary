idf_component_register(SRCS "main.c" "voice.c" "echo.c" "level.c" "codec.c" "audio.c" "network.c" "led.c" "ble_link.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES esp_driver_i2c esp_driver_i2s esp_driver_uart esp_driver_rmt esp_driver_gpio
                  xm_opus esp_hw_support mbedtls bt esp_wifi esp_event esp_netif esp_psram esp_timer spi_flash esp_app_format lwip)
target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra -Werror)
