# SX1262 radio at FL1 for both boards (decision 0028).
idf_component_register(SRCS "fl_radio.cpp"
                       INCLUDE_DIRS "include"
                       REQUIRES common
                       PRIV_REQUIRES esp_driver_gpio esp_timer jgromes__radiolib)
