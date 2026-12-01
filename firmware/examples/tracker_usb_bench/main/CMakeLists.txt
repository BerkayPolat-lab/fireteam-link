idf_component_register(SRCS "main.c" "gnss_bench.c" "nmea_status.c"
                       PRIV_INCLUDE_DIRS "../../../tracker/main"
                       PRIV_REQUIRES esp_driver_usb_serial_jtag esp_driver_spi esp_driver_gpio
                                     esp_driver_uart esp_timer)
