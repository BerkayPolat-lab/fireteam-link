idf_component_register(SRCS "main.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES common fl_radio fl_health esp_driver_gpio
                                     esp_driver_usb_serial_jtag esp_timer esp_app_format)
