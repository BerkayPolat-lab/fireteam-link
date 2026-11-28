set(srcs "main.c" "app.c" "battery.c" "board.c" "buzzer.c" "display.c" "evlog.c" "font5x7.c"
         "gnss.c" "imu.c" "inputs.c" "provisioning.c" "records.c" "state_kv.c")
# The bench console exists only in the bench build (decision 0042); the field build has no way
# to inject events or read state over USB. Component requirements are resolved before Kconfig,
# so `console` is always required; the field image links none of it because console.c is left out.
if(CONFIG_FL_BENCH_CONSOLE)
  list(APPEND srcs "console.c")
endif()
idf_component_register(SRCS ${srcs}
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES common core fl_radio fl_health nvs_flash esp_adc
                                     esp_driver_gpio esp_driver_uart esp_driver_ledc esp_driver_spi
                                     esp_lcd driver esp_timer esp_app_format console
                                     espressif__mpu6050 joltwallet__littlefs)
