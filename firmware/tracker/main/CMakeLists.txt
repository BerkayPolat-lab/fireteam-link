idf_component_register(SRCS "main.c" "battery.c" "board.c" "buzzer.c" "console.c" "gnss.c"
                            "imu.c" "inputs.c" "records.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES common fl_radio fl_health console nvs_flash esp_adc
                                     esp_driver_gpio esp_driver_uart esp_driver_ledc driver
                                     esp_timer esp_app_format espressif__mpu6050)
